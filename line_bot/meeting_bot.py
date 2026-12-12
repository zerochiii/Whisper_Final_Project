"""AI 會議助手 LINE Bot（NLP 期末專題新增）。

    cd Whisper_Final_Project
    python -m line_bot.meeting_bot            # 另開終端機：ngrok http 8000

功能：
  1. 傳語音訊息或音檔（.m4a/.mp3/.wav）→ faster-whisper 轉逐字稿 → Gemini 整理會議紀錄
     → 存 JSON → 加入知識庫 → 用 Push 傳「摘要＋決議＋待辦」
  2. 「紀錄：今天討論了…」→ 不用錄音，直接把文字當逐字稿分析（Demo 備案）
  3. 一般問題 → RAG 只查「這個群組／這個人自己」的會議紀錄
     （群組裡只回答「問」開頭或「？」結尾的訊息，避免每句聊天都插話）
  4. 指令：待辦、會議列表、說明（/help）

沿用人工智慧導論期末專題（陳又台、陳芷琳、張瀧予）的模組：
  transcribe.py（轉錄）、analyze_meeting.py（Gemini 結構化）、memory_store.py / rag_query.py（RAG，張瀧予）
LINE 骨架改寫自 NLP 第 13 週作業（line_common.py）。

環境變數（.env）：
  GEMINI_API_KEY、LINE_CHANNEL_SECRET、LINE_CHANNEL_ACCESS_TOKEN
  BOT_PORT（預設 8000）、WHISPER_MODEL（預設 small，可改 medium）
"""

import asyncio
import json
import math
import os
import re
import threading
import time
from datetime import datetime

import uuid
from urllib.parse import urlencode

from linebot.v3.messaging import DatetimePickerAction, PostbackAction

from line_bot.line_common import ROOT, Ctx, line, make_line_app, run_bot

os.chdir(ROOT)                      # memory_store 用相對路徑 ./chroma_db，一律從專案根目錄執行

from analyze_meeting import MeetingRecord, analyze_with_gemini  # noqa: E402
from memory_store import add_meeting, delete_meeting, get_vectorstore, meeting_to_documents  # noqa: E402
from rag_query import query as rag_query                         # noqa: E402

DATA_DIR = ROOT / "data"
# 實測本人 21 秒錄音：small 把「子琪」聽成「只需要」，Gemini 0/3 分對負責人；medium 3/3（docs/測試紀錄.md）
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "medium")
# Apple 晶片用 MPS 加速（medium：CPU 12.4 秒 → MPS 5.5 秒）；MPS 失敗會自動改回 CPU
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "mps")
# 轉錄時間 ÷ 音檔長度（Mac CPU + int8 + small 實測值，見 docs/測試紀錄.md），用來估計要等幾分鐘
WHISPER_RTF = float(os.environ.get("WHISPER_RTF", "0.4"))
# 預設成員（每個群組可以用「成員：A、B、C」改成自己的）
DEFAULT_MEMBERS = [m for m in re.split(r"[、,，\s]+", os.environ.get("MEETING_MEMBERS", "陳又台、陳芷琳、吳子琪")) if m]
WHISPER_TERMS = "LINE Bot、Gemini、RAG、Whisper、Demo、Word、PPT、簡報、期限、決議、待辦"
# RAG 取幾筆：原本 4 筆，實測問「Demo 什麼時候要練習」正確資料排第 5 被漏掉 → LINE Bot 用 8 筆
RAG_K = int(os.environ.get("RAG_K", "8"))
KB_LOCK = threading.Lock()          # Chroma 同一時間只讓一個執行緒寫入／查詢

# 快捷按鈕（Quick Reply）：U4 依情境換一組，預設只放最常用的 5 顆
MAIN_BUTTONS = [("📝 最新會議", "最新會議"), ("📋 待辦", "待辦"), ("🔍 查詢過去會議", "查詢過去會議"),
                ("🔁 上次待辦完成了嗎", "待辦追蹤"), ("☰ 更多", "更多")]
MORE_BUTTONS = [("🗂️ 會議列表", "會議列表"), ("📄 逐字稿", "逐字稿"), ("✏️ 修改說明", "修改"),
                ("👥 成員", "成員"), ("ℹ️ 說明", "說明"), ("⬅️ 回主選單", "主選單")]
AFTER_RECORD = [("📋 待辦", "待辦"), ("📄 逐字稿", "逐字稿"), ("🔁 上次待辦完成了嗎", "待辦追蹤"),
                ("🔍 問問題", "查詢過去會議"), ("☰ 更多", "更多")]
AFTER_QA = [("🔍 再問一題", "查詢過去會議"), ("📋 待辦", "待辦"), ("📝 最新會議", "最新會議"), ("☰ 更多", "更多")]
AFTER_TODO = [("📝 最新會議", "最新會議"), ("🔁 上次待辦完成了嗎", "待辦追蹤"), ("☰ 更多", "更多")]
EDIT_HELP = ("✏️ 修改會議紀錄（編號看「📋 待辦」）\n"
             "・完成 3　／　未完成 3\n"
             "・改負責人 3 吳子琪\n"
             "・改期限 3 12/14\n"
             "・改內容 3 完成 Word 報告\n"
             "・改狀態 3 進行中（未開始／進行中／已完成／待確認）\n"
             "・刪除待辦 3\n"
             "・新增待辦 陳芷琳 錄 Demo 影片 12/14\n"
             "・改標題 期末分工會議　／　改日期 12/10（改最新一次會議）\n"
             "・刪除上一筆（整場會議錄錯時用，會先確認）\n\n"
             "改完會同步更新知識庫，之後問問題會查到新內容。")
# 「查詢過去會議」的常見問題（群組裡問題要「？」結尾 Bot 才會回，所以都用「？」結尾）
QUESTION_BUTTONS = [("上次決定了什麼？", "上次會議決定了什麼？"), ("誰負責哪些工作？", "誰負責哪些工作？"),
                    ("哪些待辦快到期？", "哪些待辦事項快到期了？"), ("遇到哪些問題？", "最近會議提到哪些問題或風險？"),
                    ("下一步要做什麼？", "下一步要做什麼？"), ("⬅️ 回主選單", "說明")]
line.default_quick = MAIN_BUTTONS

HELP = ("🎙️ 傳語音或音檔（m4a／mp3／wav）→ 我整理成會議紀錄\n"
        "📝 沒錄音？傳「紀錄：今天決定…」\n"
        "❓ 直接問過去的會議，例如「誰負責簡報？」\n"
        "📋 待辦卡片上直接按「完成」「修改」\n\n"
        "其他功能都在下面的按鈕 👇")
GROUP_TIP = "\n\n👥 在群組裡問問題請 @我，或用「問」開頭、「？」結尾；大家聊天時我不會插話。"


# ================================================================ 核心流程（離線測試會直接呼叫）
def space_dir(space_id: str):
    d = DATA_DIR / space_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def audio_seconds(path) -> float:
    """音檔長度（秒）。faster-whisper 已經裝了 PyAV，直接拿來讀。"""
    import av
    with av.open(str(path)) as f:
        return (f.duration or 0) / 1_000_000


def get_members(space_id: str) -> list[str]:
    f = DATA_DIR / space_id / "members.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else DEFAULT_MEMBERS


def set_members(space_id: str, members: list[str]) -> None:
    (space_dir(space_id) / "members.json").write_text(json.dumps(members, ensure_ascii=False), encoding="utf-8")


def given_names(members: list[str]) -> list[str]:
    """開會時大家只叫名字：陳又台 → 又台（本來就只設名字「又台」的照原樣）。"""
    return [m[1:] if len(m) == 3 else m for m in members]


def whisper_prompt(space_id: str) -> str:
    """Whisper 的提示：全名＋名字＋專有名詞，small 模型比較不會把「芷琳」聽成「紙陵」。"""
    ms = get_members(space_id)
    nick = given_names(ms)
    who = (f"與會者：{'、'.join(ms)}" + (f"，平常叫他們{'、'.join(nick)}" if nick != ms else "") + "。") if ms else ""
    return os.environ.get("WHISPER_PROMPT") or (
        f"以下是一段中文會議錄音，請依照實際語音內容轉錄，不要摘要或改寫。{who}常見詞：{WHISPER_TERMS}。")


def transcribe_file(path, space_id: str, stamp: str) -> str:
    """沿用 transcribe.py 的 transcribe_audio()（非 CUDA 裝置用 int8）。先用 WHISPER_DEVICE，失敗改 CPU。"""
    from transcribe import transcribe_audio
    out = space_dir(space_id) / f"transcript_{stamp}.txt"
    kw = dict(audio_path=str(path), output_path=str(out), model_size=WHISPER_MODEL,
              custom_prompt=whisper_prompt(space_id))
    if WHISPER_DEVICE != "cpu":
        try:
            return transcribe_audio(**kw, device=WHISPER_DEVICE)
        except Exception as e:
            print(f"   ⚠ {WHISPER_DEVICE} 轉錄失敗（{type(e).__name__}），改用 CPU", flush=True)
    return transcribe_audio(**kw, device="cpu")


def is_daily_quota(e: Exception) -> bool:
    """免費方案「每日」額度用完（要等到隔天才恢復），重試也沒用。"""
    msg = str(e)
    return "PerDay" in msg or "per day" in msg


def is_busy_error(e: Exception) -> bool:
    msg = str(e)
    if is_daily_quota(e):
        return False
    return any(k in msg for k in ("503", "UNAVAILABLE", "high demand", "429", "RESOURCE_EXHAUSTED"))


def retry_wait(e: Exception, attempt: int) -> float:
    """要等幾秒：429 額度用完時照 Google 給的秒數（「retry in 15.6s」），最多 30 秒；其他 2、4 秒。"""
    m = re.search(r"retry in ([\d.]+)s|retryDelay['\"]?:\s*['\"]?(\d+)s", str(e))
    if m:
        return min(float(m.group(1) or m.group(2)) + 1, 30)
    return 2 * (attempt + 1)


def with_retry(fn, *args, tries: int = 3, **kw):
    """Gemini 忙碌（503）或額度暫時用完（429）時等一下再試。"""
    for i in range(tries):
        try:
            return fn(*args, **kw)
        except Exception as e:
            if i == tries - 1 or not is_busy_error(e):
                raise
            wait = retry_wait(e, i)
            print(f"   Gemini 忙碌或額度暫時用完，{wait:.0f} 秒後重試（{type(e).__name__}）", flush=True)
            time.sleep(wait)


def new_tid() -> str:
    return uuid.uuid4().hex[:8]


def save_meeting(space_id: str, record: MeetingRecord, transcript: str, source: str, stamp: str,
                 by: str | None = None):
    data = {**record.model_dump(), "transcript": transcript, "source": source,
            "space_id": space_id, "created_at": datetime.now().isoformat(timespec="seconds")}
    if by:
        data["recorded_by"] = by               # G4：誰紀錄的（LINE 暱稱）
    for t in data.get("tasks", []):
        t["id"] = new_tid()                    # 卡片按鈕用固定 id 指定待辦，不受編號變動影響
    path = space_dir(space_id) / f"meeting_{stamp}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def transcript_key(text: str) -> str:
    """比對用：拿掉時間戳記、標點、空白。"""
    text = re.sub(r"\[\d+\.\d+s\s*-\s*\d+\.\d+s\]", "", text or "")
    return re.sub(r"[\W_]+", "", text)


def find_duplicate(space_id: str, transcript: str):
    """A2：同一個空間已經有一模一樣的逐字稿（同一個音檔傳兩次、同一段文字貼兩次）就回傳那個檔案。"""
    key = transcript_key(transcript)
    if not key:
        return None
    for f in list_meeting_files(space_id):
        if transcript_key(load(f).get("transcript", "")) == key:
            return f
    return None


def pinyin(text: str) -> str:
    try:
        from pypinyin import lazy_pinyin, Style
        return " ".join(lazy_pinyin(text, style=Style.TONE))
    except ImportError:                       # 沒裝 pypinyin 也能跑，只是少了拼音提示
        return ""


def analysis_hint(space_id: str) -> str:
    """給 Gemini 的補充說明（存檔的逐字稿不加）：
    - 錄音日期：逐字稿常只說「十二月十號」，Gemini 會自己猜年份
    - 成員名單＋拼音：語音辨識常把名字聽成發音相近的詞（子琪→仔細、芷琳→紙陵），讓 Gemini 用發音比對更正
    """
    ms = get_members(space_id)
    status_rule = ("待辦的狀態只能依逐字稿明確講到的進度判斷（例如「已經做完了」才是已完成）；"
                   "沒有提到進度就填「未開始」，不可以因為期限已經過了就判斷為已完成。")
    date_hint = (f"（錄音日期：{datetime.now():%Y-%m-%d}。逐字稿有說會議日期就以逐字稿為準，"
                 f"沒說年份就用 {datetime.now():%Y} 年。{status_rule}）")
    if not ms:
        return date_hint
    roster = "、".join(f"{m}（{m[1:]} {pinyin(m[1:])}）" if len(m) == 3 else f"{m}（{pinyin(m)}）" for m in ms)
    return (f"（錄音日期：{datetime.now():%Y-%m-%d}。逐字稿有說會議日期就以逐字稿為準，"
            f"沒說年份就用 {datetime.now():%Y} 年。{status_rule}\n"
            f"與會成員（括號內是平常叫的名字和拼音）：{roster}。\n"
            "逐字稿是語音辨識的結果，成員的名字常被寫成發音相近、但不像人名的字（例如「仔細」→子琪、「紙陵」→芷琳、"
            "「又臺灣」→又台）。整理負責人時請遵守：\n"
            "1. 被當成主詞去負責事情的詞，如果不是常見的人名，就用「拼音」找發音最接近的成員，改成他的全名。\n"
            "2. 同一段話裡不同的稱呼代表不同的人，不可以把兩個不同的詞都改成同一位成員。\n"
            "3. 原本就是正常的人名（例如「明傑」「王小明」），就算不在名單裡也要保留原名。\n"
            "4. 不是當人名用的詞不要改。）")


def process_transcript(space_id: str, transcript: str, source: str, stamp: str | None = None,
                       by: str | None = None):
    """逐字稿 → Gemini 分析 → 存 JSON → 加入知識庫。回傳 (record, json_path, 各段秒數)。

    已經存過一模一樣的內容就不再分析、不重複存入，t["重複"] = True。
    """
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    t = {}
    dup = find_duplicate(space_id, transcript)
    if dup:
        print(f"   ♊ 內容和 {dup.name} 一樣，不重複存入", flush=True)
        return MeetingRecord.model_validate(load(dup)), dup, {"分析": 0.0, "存庫": 0.0, "重複": True}
    t0 = time.time()
    hint = analysis_hint(space_id)
    record = with_retry(analyze_with_gemini, f"{hint}\n{transcript}")
    t["分析"] = time.time() - t0
    path = save_meeting(space_id, record, transcript, source, stamp, by)
    t0 = time.time()
    n = kb_add(space_id, path, t)
    t["存庫"] = time.time() - t0
    print(f"   🧠 分析 {t['分析']:.1f}s、存庫 {t['存庫']:.1f}s（{n} 筆）→ {path.relative_to(ROOT)}", flush=True)
    return record, path, t


MERGE_HOURS = float(os.environ.get("MERGE_HOURS", "2"))     # G2：距離上一場會議幾小時內的紀錄視為同一場


def recent_meeting(space_id: str):
    """最新一場會議如果在 MERGE_HOURS 小時內建立或更新過，就回傳它的路徑。"""
    files = list_meeting_files(space_id)
    if not files or MERGE_HOURS <= 0:
        return None
    m = load(files[0])
    if m.get("meeting_date") not in (None, "", datetime.now().strftime("%Y-%m-%d")):
        return None                            # 明確是別天的會議（例如「12/10 第三次會議」）就不併入
    last = m.get("updated_at") or m.get("created_at")
    try:
        age = (datetime.now() - datetime.fromisoformat(last)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None
    return files[0] if age < MERGE_HOURS else None


def same_task(a: dict, b: dict) -> bool:
    from difflib import SequenceMatcher
    ta, tb = transcript_key(a.get("task", "")), transcript_key(b.get("task", ""))
    if not ta or not tb or a.get("owner") != b.get("owner"):
        return False
    return ta in tb or tb in ta or SequenceMatcher(None, ta, tb).ratio() >= 0.55


def merge_meeting(space_id: str, path, new_text: str, by: str | None, source: str = "text"):
    """G2：把新的紀錄併入同一場會議，重新整理；已打勾、手動新增的待辦保留，舊版存一份可以拆回來。"""
    old = load(path)
    if transcript_key(new_text) and transcript_key(new_text) in transcript_key(old.get("transcript", "")):
        return MeetingRecord.model_validate(old), path, {"分析": 0.0, "存庫": 0.0, "重複": True}
    (space_dir(space_id) / f".backup_{path.stem}.json").write_text(json.dumps(old, ensure_ascii=False, indent=2),
                                                                     encoding="utf-8")
    combined = (old.get("transcript", "").rstrip() + "\n" + new_text.strip()).strip()
    t0 = time.time()
    record = with_retry(analyze_with_gemini, f"{analysis_hint(space_id)}\n{combined}")
    t = {"分析": time.time() - t0, "併入": True}
    new = record.model_dump()
    kept_old = list(old.get("tasks", []))
    for nt in new.get("tasks", []):
        match = next((ot for ot in kept_old if same_task(nt, ot)), None)
        if match:
            nt["id"], nt["status"] = match.get("id") or new_tid(), match.get("status", nt["status"])
            kept_old.remove(match)
        else:
            nt["id"] = new_tid()
    # 舊的待辦沒對到：已完成或手動新增的保留，其他以重新整理的結果為準
    new["tasks"] += [ot for ot in kept_old if ot.get("status") == "已完成" or ot.get("evidence") == "手動新增"]
    contributors = list(dict.fromkeys([*(old.get("contributors") or [old.get("recorded_by")]), by]))
    old.update({**new, "meeting_date": old.get("meeting_date") or new.get("meeting_date"),
                "transcript": combined, "updated_at": datetime.now().isoformat(timespec="seconds"),
                "contributors": [c for c in contributors if c], "split_at": len(old.get("transcript", "").rstrip()),
                "split_source": source})
    old.setdefault("edit_log", []).append({"time": old["updated_at"], "user": by or "", "action": "併入新的紀錄"})
    path.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
    t0 = time.time()
    reindex(space_id, path)
    t["存庫"] = time.time() - t0
    print(f"   ➕ 併入 {path.name}：分析 {t['分析']:.1f}s、存庫 {t['存庫']:.1f}s", flush=True)
    return record, path, t


def record_or_merge(space_id: str, transcript: str, source: str, stamp: str | None, by: str | None):
    """新的紀錄：完全重複 → 不存；2 小時內有會議 → 併入；否則建立新會議。"""
    dup = find_duplicate(space_id, transcript)
    recent = recent_meeting(space_id)
    if recent and not dup:
        return merge_meeting(space_id, recent, transcript, by, source)
    return process_transcript(space_id, transcript, source, stamp, by)


def split_meeting(space_id: str, mid: str, by: str | None):
    """G2：把最後併入的那段拆成新的一場會議（舊會議還原成併入前）。"""
    path = DATA_DIR / space_id / f"{mid}.json"
    backup = DATA_DIR / space_id / f".backup_{mid}.json"
    if not path.exists() or not backup.exists():
        return None
    m = load(path)
    part = m.get("transcript", "")[m.get("split_at", 0):].strip()
    path.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
    backup.unlink()
    reindex(space_id, path)
    return process_transcript(space_id, part, m.get("split_source", "text"), None, by)


# 待辦可以被使用者修改（改負責人、期限、狀態），但摘要、逐字稿記的是當初會議講的內容 → 衝突時以待辦為準
TASK_FIRST = ("（回答規則：資料中「負責人：… 任務內容：… 期限：… 狀態：…」格式的待辦事項是使用者更正過的最新資料；"
              "如果和摘要、逐字稿、決議裡的負責人或期限不一樣，一律以待辦事項為準，不用提到舊的說法。）\n")


def mark_kb_pending(path, pending: bool) -> None:
    m = load(path)
    if pending:
        m["kb_pending"] = True
    else:
        m.pop("kb_pending", None)
    path.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")


def kb_add(space_id: str, path, t: dict) -> int:
    """存進知識庫；embedding 每日額度用完時先記成「待補」，會議紀錄照常可以用。"""
    try:
        with KB_LOCK:
            n = with_retry(add_meeting, str(path), space_id=space_id)
        if any(load(f).get("kb_pending") for f in DATA_DIR.glob("*/meeting_*.json")):
            threading.Thread(target=sync_pending_kb, daemon=True).start()   # 存得進去 = 額度恢復了，順便補上
        return n
    except Exception as e:
        if not (is_daily_quota(e) or is_busy_error(e)):
            raise
        mark_kb_pending(path, True)
        t["知識庫待補"] = True
        print(f"   ⏸ 知識庫暫時存不進去（Gemini 額度），先記成待補 → {path.name}", flush=True)
        return 0


def sync_pending_kb() -> int:
    """把「待補」的會議補進知識庫（額度恢復後呼叫）；回傳補了幾場。"""
    done = 0
    for f in DATA_DIR.glob("*/meeting_*.json"):
        if not load(f).get("kb_pending"):
            continue
        try:
            remove_from_kb_safe(f.parent.name, f)
            with KB_LOCK:
                with_retry(add_meeting, str(f), space_id=f.parent.name)
            mark_kb_pending(f, False)
            done += 1
        except Exception as e:
            print(f"   ⏸ 補知識庫失敗，下次再試（{type(e).__name__}）", flush=True)
            break
    if done:
        print(f"   ✅ 已補上 {done} 場會議的知識庫", flush=True)
    return done


def remove_from_kb_safe(space_id: str, path) -> None:
    with KB_LOCK:
        try:
            remove_from_kb(space_id, path)
        except Exception:
            pass


def ask_without_kb(space_id: str, question: str) -> str:
    """知識庫（embedding）暫時不能用時：直接把這裡最近幾場會議的內容交給 Gemini 回答。"""
    from google import genai
    from analyze_meeting import get_gemini_api_key
    blocks = []
    for f in list_meeting_files(space_id)[:8]:
        m = load(f)
        tasks = "\n".join(f"- 負責人：{t.get('owner')}，任務：{t.get('task')}，期限：{t.get('deadline') or '未指定'}，"
                           f"狀態：{t.get('status')}" for t in m.get("tasks", []))
        blocks.append(f"【{m.get('meeting_date') or '日期未指定'}｜{m.get('meeting_title', '')}】\n"
                      f"摘要：{m.get('one_sentence_summary', '')}\n重點：{'；'.join(m.get('summary_points', []))}\n"
                      f"決議：{'；'.join(d.get('decision', '') for d in m.get('decisions', []))}\n待辦：\n{tasks}\n"
                      f"下一步：{'；'.join(m.get('next_steps', []))}")
    prompt = (TASK_FIRST + "你是專題會議助手，只能根據下面的會議紀錄回答，不可以編造；找不到就說「這個問題在歷史會議中沒有記錄」。"
              "請用繁體中文簡短回答，附上會議日期或標題，不要用 Markdown。\n\n" + "\n\n".join(blocks) + f"\n\n問題：{question}")
    client = genai.Client(api_key=get_gemini_api_key())
    r = with_retry(client.models.generate_content, model="gemini-3.5-flash-lite", contents=prompt)
    return r.text or ""


def ask(space_id: str, question: str) -> str:
    if not list_meeting_files(space_id):
        return "這裡還沒有會議紀錄喔！傳語音訊息、音檔，或「紀錄：…」給我，就會開始建立。"
    t0 = time.time()
    try:
        with KB_LOCK:
            answer = with_retry(rag_query, TASK_FIRST + question, space_id=space_id, k=RAG_K)
        how = "RAG 查詢"
    except Exception as e:
        if not (is_daily_quota(e) or is_busy_error(e)):
            raise
        answer = ask_without_kb(space_id, question)            # 備援：不用 embedding
        how = "知識庫額度用完，改讀會議紀錄回答"
    print(f"   🔍 {how} {time.time() - t0:.1f}s", flush=True)
    return plain(clean_refs(answer))


def clean_refs(text: str) -> str:
    """拿掉 RAG 回答裡的「（資料 2、資料 3）」「[資料 1]」：那是內部檢索編號，使用者看不懂。"""
    text = re.sub(r"\[\s*資料\s*\d+\s*\]\s*[、,]?\s*", "", text or "")                        # [資料 1]、
    text = re.sub(r"[（(]\s*資料\s*\d+(\s*[、,與和及]\s*(資料\s*)?\d+)*\s*[）)]", "", text)    # （資料 1、資料 3）
    text = re.sub(r"資料\s*\d+(\s*[、,與和及]\s*(資料\s*)?\d+)*", "", text)                    # 裸的 資料 2、資料 3
    text = re.sub(r"[（(]\s*(依據\s*[:：])?\s*[、，,]?\s*[）)]", "", text)                        # 剩下的（依據：）
    text = re.sub(r"[（(][^（）()]*\b(next_step|transcript|decision|summary|task|risk)\b[^（）()]*[）)]", "", text)  # 內部欄位名
    text = re.sub(r"[ \t]+([，。、：；）])", r"\1", text)                                       # 「 ，」
    text = re.sub(r"[，、]\s*([）)])", r"\1", text)                                             # 「，）」
    return re.sub(r"[ \t]{2,}", " ", text)


# ================================================================ 文字整理（LINE 不顯示 Markdown）
def plain(text: str) -> str:
    """拿掉 Markdown 符號：**粗體**、# 標題、- 清單、`程式碼`。"""
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text or "")
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*]\s+", "・", text, flags=re.M)
    return text.replace("`", "").replace("*", "").strip()


def format_record(r: MeetingRecord) -> str:
    lines = [f"📝 {r.meeting_title}", f"日期：{r.meeting_date or '未指定'}", "", r.one_sentence_summary, "",
             "【重點】", *[f"・{p}" for p in r.summary_points], "", "【決議】"]
    lines += [f"・{d.decision}" for d in r.decisions] or ["・（沒有明確決議）"]
    lines += ["", "【待辦】"]
    lines += [f"・{t.owner}：{t.task}（期限：{t.deadline or '未指定'}）" for t in r.tasks] or ["・（沒有明確待辦）"]
    return plain("\n".join(lines))


def list_meeting_files(space_id: str):
    d = DATA_DIR / space_id
    return sorted(d.glob("meeting_*.json"), reverse=True) if d.is_dir() else []


def load(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def record_reply(space_id: str, path, note: str = ""):
    """U1：會議紀錄卡＋情境按鈕。note 是要放在卡片前面的一則文字（例如重複提示）。"""
    from line_bot.cards import record_card
    m = load(path)
    m["_id"] = path.stem
    numbered = [(no, t) for no, f, _i, t, _m in all_tasks(space_id) if f == path]
    card = record_card(m, numbered, has_prev=len(list_meeting_files(space_id)) >= 2)
    return ([note, card] if note else [card]), AFTER_RECORD


def result_reply(space_id: str, path, t: dict, by: str | None = None):
    """紀錄／語音處理完的回覆：會議紀錄卡；重複或併入時加一句說明，併入時多一顆「拆成新會議」。"""
    if t.get("重複"):
        return record_reply(space_id, path, DUP_NOTE.strip())
    if t.get("併入"):
        m = load(path)
        when = (m.get("created_at") or "")[11:16]
        msgs, quick = record_reply(space_id, path,
                                   f"➕ 已併入同一場會議「{m.get('meeting_title', '')}」（{when} 開始）"
                                   + (f"，由 {by} 補充" if by else "") + "。不是同一場的話按「↩️ 拆成新會議」")
        return msgs, [PostbackAction(label="↩️ 拆成新會議", data=urlencode({"act": "split", "mid": path.stem}))] + quick
    if t.get("知識庫待補"):
        return record_reply(space_id, path, "（Gemini 今天的知識庫額度用完了：紀錄和待辦照常可以用，問答會先直接讀會議紀錄回答，額度恢復後自動補上）")
    return record_reply(space_id, path)


def latest_reply(space_id: str):
    files = list_meeting_files(space_id)
    if not files:
        return "這裡還沒有會議紀錄喔！傳語音訊息、音檔，或「紀錄：…」給我。"
    return record_reply(space_id, files[0])


def todos_card_reply(space_id: str):
    """U1：尚未完成的待辦卡（每項有完成／修改按鈕）。"""
    from line_bot.cards import todo_card
    tasks = all_tasks(space_id)
    if not tasks:
        return "這裡還沒有會議紀錄喔！"
    items = [(no, t, m) for no, _f, _i, t, m in tasks if t.get("status") != "已完成"]
    done = len(tasks) - len(items)
    if not items:
        return f"📋 全部都完成了 🎉（共 {done} 項）", AFTER_TODO
    return [todo_card(items, done)], AFTER_TODO


def transcript_text(space_id: str) -> str:
    """U6：最新一次會議的逐字稿（拿掉時間戳記），方便核對有沒有聽錯。"""
    files = list_meeting_files(space_id)
    if not files:
        return "這裡還沒有會議紀錄喔！"
    m = load(files[0])
    body = re.sub(r"\[\d+\.\d+s\s*-\s*\d+\.\d+s\]\s*", "", m.get("transcript", "")).replace("﹐", "，").strip()
    kind = "語音辨識結果，可能有聽錯的字" if m.get("source") == "audio" else "貼上的文字"
    return (f"📄 逐字稿：{m.get('meeting_title', '')}（{m.get('meeting_date') or '日期未指定'}）\n"
            f"（{kind}）\n\n{body or '（沒有內容）'}")


def latest_text(space_id: str) -> str:
    files = list_meeting_files(space_id)
    if not files:
        return "這裡還沒有會議紀錄喔！傳語音訊息、音檔，或「紀錄：…」給我。"
    return format_record(MeetingRecord.model_validate(load(files[0])))


def all_tasks(space_id: str) -> list[tuple[int, object, int, dict, dict]]:
    """這個空間的所有待辦，從最舊的會議開始編號（新增會議不會讓舊編號改變）。
    回傳 [(編號, json 路徑, 在該會議的第幾項, 待辦 dict, 會議 dict)]"""
    out, n = [], 0
    for f in reversed(list_meeting_files(space_id)):
        m = load(f)
        if any(not t.get("id") for t in m.get("tasks", [])):      # 舊資料補上 id（不影響知識庫內容）
            for t in m["tasks"]:
                t.setdefault("id", new_tid())
            f.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
        for i, t in enumerate(m.get("tasks", [])):
            n += 1
            out.append((n, f, i, t, m))
    return out


def task_line(no: int, t: dict) -> str:
    return (f"#{no} {t.get('owner', '未指定')}：{t.get('task', '')}"
            f"（期限：{t.get('deadline') or '未指定'}，{t.get('status', '待確認')}）")


def todo_buttons(space_id: str) -> list[tuple[str, str]]:
    """B1：每項未完成待辦一顆「✅ 完成」按鈕（Quick Reply 最多 13 顆，留 2 顆給修改／回主選單）。"""
    items = [(f"✅ #{no} {t.get('owner', '')}：{t.get('task', '')}", f"完成 {no}")
             for no, _, _, t, _m in all_tasks(space_id) if t.get("status") != "已完成"][:11]
    return items + [("✏️ 修改", "修改"), ("⬅️ 回主選單", "說明")] if items else []


def todos_reply(space_id: str):
    """待辦列表＋打勾按鈕；全部完成就用主按鈕。"""
    text, btns = todos_text(space_id), todo_buttons(space_id)
    return (text + "\n\n👇 點按鈕直接標成已完成", btns) if btns else text


def todos_text(space_id: str) -> str:
    tasks = all_tasks(space_id)
    if not tasks:
        return "這裡還沒有會議紀錄喔！"
    lines = [task_line(no, t) + f"〔{m.get('meeting_date') or m.get('created_at', '')[:10]}〕"
             for no, _, _, t, m in tasks if t.get("status") != "已完成"]
    done = sum(1 for *_, t, _m in tasks if t.get("status") == "已完成")
    return ("📋 尚未完成的待辦事項\n" + ("\n".join(lines) if lines else "全部都完成了 🎉")
            + (f"\n\n✅ 已完成 {done} 項（沒列出，所以編號會跳號）" if done else "")
            + "\n✏️ 要改負責人、期限請按「✏️ 修改」")


def meetings_text(space_id: str, n: int = 5) -> str:
    files = list_meeting_files(space_id)[:n]
    if not files:
        return "這裡還沒有會議紀錄喔！"
    lines = []
    for i, f in enumerate(files, 1):
        m = load(f)
        lines.append(f"{i}. {m.get('meeting_title', '未命名會議')}\n"
                     f"   {m.get('meeting_date') or '日期未指定'}｜待辦 {len(m.get('tasks', []))} 項"
                     f"｜{'語音' if m.get('source') == 'audio' else '文字'}")
    return f"🗂️ 最近 {len(files)} 次會議\n" + "\n".join(lines)


# ================================================================ 上次的待辦完成了嗎？（B2）
from pydantic import BaseModel, Field                     # noqa: E402


class TaskCheck(BaseModel):
    no: int = Field(description="上次待辦的編號")
    result: str = Field(description="已完成、未完成、無法判斷 三選一")
    evidence: str = Field(description="本次會議逐字稿或待辦中的簡短依據；無法判斷就寫「本次會議沒有提到」")


class FollowUp(BaseModel):
    checks: list[TaskCheck] = Field(description="每一項上次待辦的檢查結果")
    new_task_nos: list[int] = Field(description="本次待辦中，真正新出現的項目編號；上次待辦的延續、完成回報都不算")


def follow_up(space_id: str) -> str:
    files = list_meeting_files(space_id)
    if len(files) < 2:
        return "至少要有兩次會議紀錄，才能比對上次的待辦喔！"
    cur, prev = load(files[0]), load(files[1])
    prev_tasks = prev.get("tasks", [])
    if not prev_tasks:
        return f"上次會議「{prev.get('meeting_title', '')}」沒有待辦事項。"
    listing = "\n".join(f"{i}. {t.get('owner')}：{t.get('task')}（期限 {t.get('deadline') or '未指定'}）"
                        for i, t in enumerate(prev_tasks, 1))
    cur_list = cur.get("tasks", [])
    cur_tasks = "\n".join(f"{i}. {t.get('owner')}：{t.get('task')}" for i, t in enumerate(cur_list, 1))
    prompt = (
        "你是專題會議助手。請比對「上次會議的待辦」和「本次會議」的內容，"
        "判斷每一項上次待辦在本次會議中是否已完成。只能根據本次會議內容判斷，不可以猜；"
        "本次會議沒提到就填「無法判斷」。另外在本次待辦中挑出真正新出現的項目編號"
        "（如果只是上次某項待辦的延續、或是在回報上次的待辦已完成，就不算新增）。請用繁體中文。\n\n"
        f"【上次會議：{prev.get('meeting_title')}（{prev.get('meeting_date')}）的待辦】\n{listing}\n\n"
        f"【本次會議：{cur.get('meeting_title')}（{cur.get('meeting_date')}）】\n"
        f"本次待辦：\n{cur_tasks or '（無）'}\n逐字稿：\n{cur.get('transcript', '')[:6000]}")
    from google import genai
    from analyze_meeting import get_gemini_api_key
    client = genai.Client(api_key=get_gemini_api_key())
    t0 = time.time()
    r = with_retry(client.models.generate_content, model="gemini-3.5-flash-lite", contents=prompt,
                   config={"response_mime_type": "application/json", "response_schema": FollowUp})
    res: FollowUp = r.parsed or FollowUp.model_validate_json(r.text)
    print(f"   🔁 待辦比對 {time.time() - t0:.1f}s", flush=True)
    groups = {"已完成": [], "未完成": [], "無法判斷": []}
    by_no = {c.no: c for c in res.checks}
    for i, t in enumerate(prev_tasks, 1):
        c = by_no.get(i)
        if t.get("status") == "已完成":                  # 手動標成已完成的，以人工為準
            result, ev = "已完成", "已手動標記完成"
        else:
            result, ev = (c.result, c.evidence) if c and c.result in groups else ("無法判斷", "本次會議沒有提到")
        groups[result].append(f"・{t.get('owner')}：{t.get('task')}\n  └ {ev}")
    out = [f"🔁 上次待辦追蹤\n上次：{prev.get('meeting_title')}（{prev.get('meeting_date') or '未指定'}）\n"
           f"本次：{cur.get('meeting_title')}（{cur.get('meeting_date') or '未指定'}）"]
    for k, emoji in (("已完成", "✅"), ("未完成", "⏳"), ("無法判斷", "❔")):
        if groups[k]:
            out.append(f"\n{emoji} {k}（{len(groups[k])}）\n" + "\n".join(groups[k]))
    new = [cur_list[n - 1] for n in res.new_task_nos
           if 1 <= n <= len(cur_list) and cur_list[n - 1].get("status") != "已完成"]
    if new:
        out.append(f"\n🆕 本次新增（{len(new)}）\n" + "\n".join(f"・{t.get('owner')}：{t.get('task')}" for t in new))
    return plain("\n".join(out))


# ================================================================ 修改會議紀錄與待辦（B0）
STATUSES = ("未開始", "進行中", "已完成", "待確認")
pending_delete: dict[str, tuple[float, object]] = {}      # space_id → (時間, 等待確認刪除的 json)


def norm_date(s: str) -> str:
    """12/14、12-14、2026/12/14 → 2026-12-14；看不懂就原樣保留。"""
    s = s.strip()
    m = re.fullmatch(r"(?:(\d{4})[/-])?(\d{1,2})[/-](\d{1,2})", s)
    if not m:
        return s
    y = int(m.group(1) or datetime.now().year)
    return f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def remove_from_kb(space_id: str, path) -> int:
    """把這場會議從知識庫刪掉（呼叫前要拿 KB_LOCK）。
    較早存入的資料沒有 source 欄位 → 改用 空間＋標題＋日期 找。"""
    n = delete_meeting(str(path), space_id=space_id)
    if n == 0:
        m = load(path)
        db = get_vectorstore()
        where = {"$and": [{"space_id": space_id}, {"title": m.get("meeting_title", "")},
                          {"date": m.get("meeting_date") or "unknown"}]}
        ids = db._collection.get(where=where)["ids"]
        if ids:
            db._collection.delete(ids=ids)
        n = len(ids)
    return n


def reindex(space_id: str, path) -> None:
    """同 _reindex；embedding 額度用完時先記成待補，修改本身照常成功。"""
    try:
        _reindex(space_id, path)
    except Exception as e:
        if not (is_daily_quota(e) or is_busy_error(e)):
            raise
        mark_kb_pending(path, True)
        print(f"   ⏸ 知識庫暫時更新不了（Gemini 額度），先記成待補 → {path.name}", flush=True)


def _reindex(space_id: str, path) -> None:
    """JSON 改過之後讓知識庫跟上：只刪掉內容變了的、只新增新的內容，沒變的不動。
    （每筆新內容都要 embedding；免費額度每分鐘 100 筆，改一個待辦只花 1 筆而不是整場 8–9 筆）"""
    with KB_LOCK:
        db = get_vectorstore()
        col = db._collection
        where = {"$and": [{"space_id": space_id}, {"source": path.name}]}
        old = col.get(where=where, include=["documents"])
        if not old["ids"]:                     # 較早存入、沒有 source 欄位的資料 → 整場重建
            n = remove_from_kb(space_id, path)
            added = with_retry(add_meeting, str(path), space_id=space_id)
            print(f"   ♻️ 重建知識庫（整場）：刪 {n} 筆、加 {added} 筆 → {path.name}", flush=True)
            return
        new_docs = meeting_to_documents(load(path), space_id=space_id)
        for d in new_docs:
            d.metadata["source"] = path.name
        old_by_text = dict(zip(old["documents"], old["ids"]))
        new_texts = {d.page_content for d in new_docs}
        stale = [i for txt, i in old_by_text.items() if txt not in new_texts]
        fresh = [d for d in new_docs if d.page_content not in old_by_text]
        if stale:
            col.delete(ids=stale)
        if fresh:
            with_retry(db.add_documents, fresh, ids=[f"meeting-{uuid.uuid4().hex}" for _ in fresh])
    print(f"   ♻️ 更新知識庫：刪 {len(stale)} 筆、加 {len(fresh)} 筆（沒變的 {len(new_docs) - len(fresh)} 筆不動）→ {path.name}",
          flush=True)


def save_edit(space_id: str, path, m: dict, who: str | None, action: str) -> None:
    m.setdefault("edit_log", []).append(
        {"time": datetime.now().isoformat(timespec="seconds"), "user": who or "", "action": action})
    path.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    reindex(space_id, path)


def find_task(space_id: str, no: int):
    for item in all_tasks(space_id):
        if item[0] == no:
            return item
    return None


def find_task_id(space_id: str, tid: str):
    for item in all_tasks(space_id):
        if item[3].get("id") == tid:
            return item
    return None


def edit_task(space_id: str, who: str | None, cmd: str, no: int, value: str = "") -> str:
    item = find_task(space_id, no)
    if not item:
        return f"找不到 #{no}，請先按「📋 待辦」看編號。"
    _, path, i, t, m = item
    before = task_line(no, t)
    if cmd == "完成":
        t["status"] = "已完成"
    elif cmd == "未完成":
        t["status"] = "進行中"
    elif cmd == "改狀態":
        if value not in STATUSES:
            return "狀態只能是：" + "、".join(STATUSES)
        t["status"] = value
    elif cmd == "改負責人":
        t["owner"] = value
    elif cmd == "改期限":
        t["deadline"] = norm_date(value)
    elif cmd == "改內容":
        t["task"] = value
    elif cmd == "刪除待辦":
        m["tasks"].pop(i)
        save_edit(space_id, path, m, who, f"刪除待辦：{before}")
        return f"🗑️ 已刪除：{before}\n（之後的編號會往前移一號，請重新按「📋 待辦」查看）"
    m["tasks"][i] = t
    save_edit(space_id, path, m, who, f"{cmd}：{before} → {task_line(no, t)}")
    return f"✏️ 已更新\n{task_line(no, t)}"


def add_task(space_id: str, who: str | None, args: str) -> str:
    files = list_meeting_files(space_id)
    if not files:
        return "這裡還沒有會議紀錄，沒辦法新增待辦喔！"
    parts = args.split()
    if len(parts) < 2:
        return "格式：新增待辦 負責人 內容 期限（期限可省略）\n例如：新增待辦 陳芷琳 錄 Demo 影片 12/14"
    deadline = None
    if re.fullmatch(r"(\d{4}[/-])?\d{1,2}[/-]\d{1,2}", parts[-1]) and len(parts) >= 3:
        deadline = norm_date(parts.pop())
    owner, task = parts[0], " ".join(parts[1:])
    path = files[0]
    m = load(path)
    t = {"owner": owner, "task": task, "deadline": deadline, "status": "未開始", "evidence": "手動新增", "id": new_tid()}
    m.setdefault("tasks", []).append(t)
    save_edit(space_id, path, m, who, f"新增待辦：{owner}：{task}")
    no = all_tasks(space_id)[-1][0] if path == list_meeting_files(space_id)[0] else "?"
    return f"➕ 已加到「{m.get('meeting_title', '最新會議')}」\n{task_line(no, t)}"


def edit_latest(space_id: str, who: str | None, field: str, value: str) -> str:
    files = list_meeting_files(space_id)
    if not files:
        return "這裡還沒有會議紀錄喔！"
    path = files[0]
    m = load(path)
    key = {"改標題": "meeting_title", "改日期": "meeting_date"}[field]
    old = m.get(key)
    m[key] = norm_date(value) if key == "meeting_date" else value
    save_edit(space_id, path, m, who, f"{field}：{old} → {m[key]}")
    return f"✏️ 最新會議已更新：{old} → {m[key]}"


def ask_delete_latest(space_id: str):
    files = list_meeting_files(space_id)
    if not files:
        return "這裡還沒有會議紀錄喔！"
    pending_delete[space_id] = (time.time(), files[0])
    m = load(files[0])
    return (f"確定要刪除「{m.get('meeting_title', '未命名會議')}」（{m.get('meeting_date') or '日期未指定'}）嗎？\n"
            "會從會議紀錄和知識庫一起移除，刪掉就救不回來。2 分鐘內有效。",
            [("🗑️ 確定刪除", "確定刪除"), ("取消", "取消刪除")])


def confirm_delete(space_id: str) -> str:
    ts, path = pending_delete.pop(space_id, (0, None))
    if not path or time.time() - ts > 120 or not path.exists():
        return "沒有等待刪除的會議（或已超過 2 分鐘），請重新按「刪除上一筆」。"
    m = load(path)
    with KB_LOCK:
        n = remove_from_kb(space_id, path)
    path.unlink()
    print(f"   🗑️ 刪除會議 {path.name}（知識庫 {n} 筆）", flush=True)
    return f"🗑️ 已刪除「{m.get('meeting_title', '未命名會議')}」"


EDIT_RE = re.compile(r"^(完成|未完成|改狀態|改負責人|改期限|改內容|刪除待辦)\s*#?(\d+)\s*(.*)$", re.S)


def handle_edit(ctx: Ctx, t: str):
    """修改類指令；不是修改指令就回傳 None。"""
    m = EDIT_RE.match(t)
    if m:
        cmd, no, value = m.group(1), int(m.group(2)), m.group(3).strip()
        if cmd in ("改狀態", "改負責人", "改期限", "改內容") and not value:
            return f"請在編號後面加上新的內容，例如「{cmd} {no} …」"
        out = edit_task(ctx.space_id, who(ctx), cmd, no, value)
        btns = todo_buttons(ctx.space_id)
        if cmd == "完成" and out.startswith("✏️") and btns:          # 打勾後接著顯示剩下的
            return out + f"\n\n還有 {len(btns) - 2} 項未完成，可以繼續點 👇", btns
        return out
    if t.startswith("新增待辦"):
        return add_task(ctx.space_id, who(ctx), t[4:].strip())
    for field in ("改標題", "改日期"):
        if t.startswith(field):
            value = t[len(field):].strip(" ：:")
            return edit_latest(ctx.space_id, who(ctx), field, value) if value else f"格式：{field} 新的內容"
    if t in ("刪除上一筆", "刪除最新會議"):
        return ask_delete_latest(ctx.space_id)
    if t == "確定刪除":
        return confirm_delete(ctx.space_id)
    if t == "取消刪除":
        pending_delete.pop(ctx.space_id, None)
        return "好的，沒有刪除。"
    return None


# ================================================================ 轉錄佇列（一次只轉一個）
queue: asyncio.Queue | None = None
busy = {"now": False}


async def start_worker():
    global queue
    queue = asyncio.Queue()
    asyncio.create_task(asyncio.to_thread(sync_pending_kb))
    asyncio.create_task(worker())
    print(f"🎙️ 轉錄佇列已啟動（Whisper 模型：{WHISPER_MODEL}，{WHISPER_DEVICE} + int8，失敗改 CPU）", flush=True)


async def worker():
    while True:
        ctx, path, name = await queue.get()
        busy["now"] = True
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            if not ctx.is_group:                       # 一對一：等轉錄時顯示「輸入中…」（最多 60 秒）
                await asyncio.sleep(1)                 # 等「收到」那則 reply 先送出，不然動畫會被它蓋掉
                await line.loading(ctx.space_id, 60)
            t0 = time.time()
            transcript = await asyncio.to_thread(transcribe_file, path, ctx.space_id, stamp)
            t_tr = time.time() - t0
            print(f"   🎧 轉錄 {t_tr:.1f}s（{len(transcript)} 字）", flush=True)
            if not transcript.strip():
                await line.push(ctx.space_id, "😥 這段錄音沒有聽到說話內容，請再錄一次（靠近麥克風一點）。")
                continue
            record, meeting_path, t = await asyncio.to_thread(record_or_merge, ctx.space_id, transcript, "audio",
                                                              stamp, ctx.name)
            await line.push(ctx.space_id, result_reply(ctx.space_id, meeting_path, t, ctx.name))
            print(f"✅ 語音處理完成：轉錄 {t_tr:.1f}s + 分析 {t['分析']:.1f}s + 存庫 {t['存庫']:.1f}s"
                  f" = {t_tr + t['分析'] + t['存庫']:.1f}s", flush=True)
        except Exception as e:
            print(f"❌ 語音處理失敗：{type(e).__name__}: {e}", flush=True)
            hint = "Gemini 目前太忙，請過幾分鐘再傳一次。" if is_busy_error(e) else "請換一段錄音再試，或改用「紀錄：…」貼文字。"
            try:
                await line.push(ctx.space_id, f"❌ 處理「{name}」失敗（{type(e).__name__}）。\n{hint}")
            except Exception as e2:
                print(f"   連錯誤訊息都推播失敗：{type(e2).__name__}: {e2}", flush=True)
        finally:
            busy["now"] = False
            try:                                       # 錄音留在 data/<space_id>/，之後可以換模型重新測試
                path.rename(space_dir(ctx.space_id) / f"audio_{stamp}{path.suffix}")
            except Exception:
                pass
            queue.task_done()


# ================================================================ LINE 事件
def fmt_len(seconds: float) -> str:
    return f"{seconds:.0f} 秒" if seconds < 60 else f"{seconds // 60:.0f} 分 {seconds % 60:.0f} 秒"


async def on_audio(ctx: Ctx, path, duration_ms, name: str) -> str:
    try:
        seconds = (duration_ms or 0) / 1000 or await asyncio.to_thread(audio_seconds, path)
    except Exception:
        seconds = 0
    ahead = queue.qsize() + (1 if busy["now"] else 0)
    await queue.put((ctx, path, name))
    est = seconds * WHISPER_RTF + 8                     # 轉錄＋Gemini 分析＋存庫（實測 7–14 秒的語音約 8 秒）
    wait = f"約 {math.ceil(est / 10) * 10} 秒" if est < 60 else f"約 {math.ceil(est / 60)} 分鐘"
    msg = f"🎙️ 收到{name}（{fmt_len(seconds)}），正在整理，{wait}後傳給你。"
    if ahead:
        msg += f"\n前面還有 {ahead} 個檔案在排隊，請稍等。"
    return msg


NEXT_TIP = "\n\n👉 點「📋 待辦」打勾，聽錯的地方按「✏️ 修改」更正"
GREETINGS = {"你好", "您好", "哈囉", "嗨", "hi", "Hi", "hello", "Hello", "安安", "早安", "午安", "晚安"}
DUP_NOTE = "♊ 這段內容之前已經存過了，沒有重複存入。以下是原本的紀錄：\n\n"
RECORD_RE = re.compile(r"^紀錄\s*[:：]?\s*", re.S)


INTENTS = [   # G1：常見口語說法 → 指令（整句比對，避免聊天時誤觸）
    ("待辦追蹤", r"(上次|之前)的?(待辦|代辦|工作).*(完成|做完|進度)|(待辦|代辦)(追蹤|進度)"),
    ("待辦", r"(請|幫我)?(看|查|列出|顯示)?(一下)?(目前|現在|最新|我們|大家|所有)?的?(待辦|代辦|待做|todo|工作清單)"
             r"(事項|清單|列表|有哪些|有什麼|是什麼)?"),
    ("最新會議", r"(請|幫我)?(看|查|顯示)?(一下)?(最新|最近|上次|剛剛|今天)的?(一次)?(會議|開會)(的)?(紀錄|記錄|內容|摘要|重點)?"
                 r"|(會議)(紀錄|記錄|摘要|重點)"),
    ("會議列表", r"(所有|全部|之前|過去)?的?會議(列表|清單)|開過(哪些|幾次)會"),
    ("逐字稿", r"(看|顯示)?(一下)?(逐字稿|原文)"),
    ("說明", r"怎麼用|如何使用|使用說明|教學|功能|你會什麼|你能做什麼|你可以做什麼|選單|menu"),
]


def canonical(t: str) -> str:
    """把口語說法換成指令，例如「目前的代辦」→「待辦」；對不到就原樣回傳。"""
    s = re.sub(r"[\s，。、！!？?～~…：:]+", "", t).lower()
    for _ in range(2):                                          # 「給我看一下嗎」這種疊在一起的句尾
        s = re.sub(r"(給我看|給我|看看|一下)?(了)?(呢|嗎|吧|啊|喔|哦|啦)?$", "", s)
    if not s or len(s) > 16:
        return t
    for cmd, pat in INTENTS:
        if re.fullmatch(f"(?:{pat})", s):
            return cmd
    return t


def help_reply(ctx: Ctx, greeting: str = ""):
    from line_bot.cards import help_card
    card = help_card(ctx.is_group)
    return ([greeting, card] if greeting else [card]), MAIN_BUTTONS


def who(ctx: Ctx) -> str:
    return ctx.name or (ctx.user_id or "")[:8]


async def on_text(ctx: Ctx, text: str):
    t = text.strip()
    if ctx.mentioned and not t:                                # G3：群組裡只 @Bot → 叫出選單
        return help_reply(ctx)
    t = canonical(t)
    waiting = take_pending(ctx)
    if waiting and t not in ("取消", "說明", "主選單"):          # U2：上一步按了「改內容／其他人」，這則就是新的值
        return await asyncio.to_thread(apply_pending, ctx, waiting, t)
    if t == "取消":
        return "好的，已取消。"
    if t in ("主選單", "選單"):
        return "請選擇 👇"
    if t == "更多":
        return "更多功能 👇", MORE_BUTTONS
    if t == "逐字稿":
        return transcript_text(ctx.space_id)
    if t in ("說明", "/help", "help", "使用說明"):
        return help_reply(ctx)
    if t in GREETINGS:
        return help_reply(ctx, f"嗨{(' ' + ctx.name) if ctx.name else ''} 👋 我是 AI 會議助手！")
    if t in ("待辦", "代辦"):
        return await asyncio.to_thread(todos_card_reply, ctx.space_id)
    if t == "會議列表":
        return meetings_text(ctx.space_id)
    if t in ("最新會議", "上次會議", "最近一次會議"):
        return await asyncio.to_thread(latest_reply, ctx.space_id)
    if t in ("查詢過去會議", "查詢", "問問題"):
        tip = "請點下面的常見問題，或直接打字問我" + ("（群組裡請 @我，或用「問」開頭、「？」結尾）" if ctx.is_group else "") + "："
        return tip, QUESTION_BUTTONS
    if t in ("待辦追蹤", "上次待辦", "上次的待辦完成了嗎？", "上次的待辦完成了嗎"):
        return await asyncio.to_thread(follow_up, ctx.space_id)
    if t in ("修改", "修改說明", "編輯"):
        return EDIT_HELP, [("📋 待辦", "待辦"), ("🗑️ 刪除上一筆", "刪除上一筆"), ("⬅️ 回主選單", "說明")]
    edited = await asyncio.to_thread(handle_edit, ctx, t)
    if edited is not None:
        return edited
    if t.startswith("成員"):
        names = [n for n in re.split(r"[、,，\s]+", re.sub(r"^成員\s*[:：]?", "", t)) if n]
        if not names:
            ms = get_members(ctx.space_id)
            return (("目前的成員：" + "、".join(ms)) if ms else "目前沒有設定成員") + \
                "\n要修改請傳「成員：王小明、李小華」，改回預設傳「成員：預設」"
        if names[0] in ("無", "沒有", "清除", "清空", "none", "預設"):
            if names[0] == "預設":
                (space_dir(ctx.space_id) / "members.json").unlink(missing_ok=True)
                return "好的 👍 成員改回預設：" + "、".join(DEFAULT_MEMBERS)
            set_members(ctx.space_id, [])
            return "好的 👍 已清空成員名單，錄音時不會特別更正人名。\n要設定請傳「成員：王小明、李小華」"
        set_members(ctx.space_id, names)
        return "好的 👍 這裡的成員設定為：" + "、".join(names) + "\n之後的錄音會優先辨識這些名字。"
    if t.startswith("紀錄"):
        body = RECORD_RE.sub("", t, count=1).strip()
        if len(body) < 10:
            return "請在「紀錄：」後面貼上會議內容，例如：\n紀錄：今天決定下週三交報告，又台負責簡報。"
        record, path, t2 = await asyncio.to_thread(record_or_merge, ctx.space_id, body, "text", None, ctx.name)
        return result_reply(ctx.space_id, path, t2, ctx.name)
    if ctx.is_group and not (ctx.mentioned or t.startswith("問") or t.endswith(("?", "？"))):
        return None                                   # 群組裡的一般聊天不回
    question = re.sub(r"^問\s*[:：]?\s*", "", t)
    return await asyncio.to_thread(ask, ctx.space_id, question), AFTER_QA


# ================================================================ U2／U3：卡片按鈕（postback）點選式修改
PENDING: dict[tuple, dict] = {}          # (space_id, user_id) → 等使用者打字輸入的修改（改內容、其他負責人）


def take_pending(ctx: Ctx):
    p = PENDING.pop((ctx.space_id, ctx.user_id), None)
    return p if p and time.time() - p["ts"] < 180 else None


def apply_pending(ctx: Ctx, p: dict, value: str):
    item = find_task_id(ctx.space_id, p["tid"])
    if not item:
        return "這項待辦已經不存在了。"
    cmd = {"content": "改內容", "owner": "改負責人"}[p["act"]]
    return edited_reply(ctx, item[0], edit_task(ctx.space_id, who(ctx), cmd, item[0], value), p["tid"])


def edited_reply(ctx: Ctx, no: int, out: str, tid: str):
    if ctx.is_group and ctx.name:                              # G4：群組裡讓大家知道是誰改的
        out = out.replace("✏️ 已更新", f"✏️ {ctx.name} 更新了", 1)
    return out, [PostbackAction(label="✏️ 再改這項", data=urlencode({"act": "edit", "tid": tid})),
                 ("📋 待辦", "待辦"), ("☰ 更多", "更多")]


def edit_menu(item):
    no, _f, _i, t, _m = item
    tid = t["id"]
    today = datetime.now().strftime("%Y-%m-%d")
    init = t.get("deadline") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t.get("deadline") or "") else today
    return (f"要修改哪裡？\n{task_line(no, t)}", [
        PostbackAction(label="👤 負責人", data=urlencode({"act": "owner_menu", "tid": tid})),
        DatetimePickerAction(label="📅 期限", data=urlencode({"act": "deadline", "tid": tid}), mode="date", initial=init),
        PostbackAction(label="📝 內容", data=urlencode({"act": "content", "tid": tid})),
        PostbackAction(label="🔄 狀態", data=urlencode({"act": "status_menu", "tid": tid})),
        PostbackAction(label="🗑️ 刪除", data=urlencode({"act": "del_ask", "tid": tid})),
        ("取消", "取消")])


def handle_postback(ctx: Ctx, data: dict, params: dict):
    act, tid = data.get("act"), data.get("tid", "")
    if act == "plain":                                         # G6：文字版，方便複製貼上
        f = DATA_DIR / ctx.space_id / f"{data.get('mid', '')}.json"
        if not f.exists():
            return "找不到這場會議（可能被刪除了）。"
        return format_record(MeetingRecord.model_validate(load(f))), AFTER_RECORD
    if act == "split":                                         # G2：拆成新會議
        res = split_meeting(ctx.space_id, data.get("mid", ""), who(ctx))
        if not res:
            return "這場會議已經拆開過了，或找不到原本的資料。", AFTER_RECORD
        _rec, path, t = res
        msgs, quick = record_reply(ctx.space_id, path, "↩️ 已拆成新的一場會議，原本那場已還原。")
        return msgs, quick
    if act == "hint_voice":                                    # G3：教學卡的按鈕（手機會直接打開錄音／鍵盤）
        return "🎙️ 按住輸入框旁的麥克風說話，放開就會傳給我。\n建議 15 秒以上，講清楚「誰負責什麼、期限、決議」。"
    if act == "hint_record":
        return "📝 在輸入框「紀錄：」後面打上會議內容再送出，例如：\n紀錄：今天決定 12/14 交報告，又台負責 PPT。"
    item = find_task_id(ctx.space_id, tid)
    if not item:
        return "這項待辦已經不存在了（可能被刪除了），請重新按「📋 待辦」。", AFTER_TODO
    no, _f, _i, t, _m = item
    cancel = ("取消", "取消")
    if act == "done":
        if t.get("status") == "已完成":
            return f"這項已經完成了 👍\n{task_line(no, t)}", AFTER_TODO
        out = edit_task(ctx.space_id, who(ctx), "完成", no)
        left = sum(1 for *_x, tt, _m2 in all_tasks(ctx.space_id) if tt.get("status") != "已完成")
        head = f"✅ {ctx.name} 完成了" if (ctx.is_group and ctx.name) else "✅ 已完成"
        return out.replace("✏️ 已更新", head) + (f"\n\n還有 {left} 項未完成" if left else "\n\n🎉 全部完成了！"), AFTER_TODO
    if act == "edit":
        return edit_menu(item)
    if act == "owner_menu":
        members = get_members(ctx.space_id)
        return f"要改成誰負責？\n{task_line(no, t)}", (
            [PostbackAction(label=f"👤 {m}"[:20], data=urlencode({"act": "owner", "tid": tid, "v": m})) for m in members][:10]
            + [PostbackAction(label="✍️ 其他人（打字）", data=urlencode({"act": "owner_input", "tid": tid})), cancel])
    if act == "owner":
        return edited_reply(ctx, no, edit_task(ctx.space_id, who(ctx), "改負責人", no, data.get("v", "")), tid)
    if act in ("owner_input", "content"):
        PENDING[(ctx.space_id, ctx.user_id)] = {"act": "owner" if act == "owner_input" else "content",
                                                "tid": tid, "ts": time.time()}
        what = "負責人的名字" if act == "owner_input" else "新的待辦內容"
        return f"請直接輸入{what}（3 分鐘內有效）\n目前：{task_line(no, t)}", [cancel]
    if act == "deadline":
        date = (params or {}).get("date")
        if not date:
            return "沒有收到日期，請再選一次。", AFTER_TODO
        return edited_reply(ctx, no, edit_task(ctx.space_id, who(ctx), "改期限", no, date), tid)
    if act == "status_menu":
        return f"要改成什麼狀態？\n{task_line(no, t)}", (
            [PostbackAction(label=st, data=urlencode({"act": "status", "tid": tid, "v": st})) for st in STATUSES] + [cancel])
    if act == "status":
        return edited_reply(ctx, no, edit_task(ctx.space_id, who(ctx), "改狀態", no, data.get("v", "")), tid)
    if act == "del_ask":
        return f"確定要刪除這項待辦嗎？\n{task_line(no, t)}", [
            PostbackAction(label="🗑️ 確定刪除", data=urlencode({"act": "del", "tid": tid})), cancel]
    if act == "del":
        return edit_task(ctx.space_id, who(ctx), "刪除待辦", no).split("\n")[0], AFTER_TODO
    return "看不懂這個按鈕，請重新按「📋 待辦」。", AFTER_TODO


async def on_postback(ctx: Ctx, data: dict, params: dict):
    return await asyncio.to_thread(handle_postback, ctx, data, params)


async def on_follow(ctx: Ctx):
    return help_reply(ctx, "嗨！謝謝你加我好友 👋 我是 AI 會議助手，下面是使用方式：")


async def on_join(ctx: Ctx):
    return help_reply(ctx, "大家好！我是 AI 會議助手 👋 開會時傳語音給我，我會整理成會議紀錄和待辦。")


app = make_line_app(on_text, on_audio, "AI 會議助手 Bot", on_follow=on_follow, on_join=on_join, on_postback=on_postback,
                    on_startup=start_worker)

if __name__ == "__main__":
    run_bot(app, "AI 會議助手 Bot")
