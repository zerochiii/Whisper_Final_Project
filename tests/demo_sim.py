"""Demo 彩排模擬器（NLP 期末專題新增）：不經過 LINE、不用推播額度，跑完整場 Demo。

    cd Whisper_Final_Project
    python -m tests.demo_sim

做法：
  - 在程式裡直接啟動 Bot 的 FastAPI app，用 .env 的 Channel secret 幫模擬事件簽章，
    走跟正式一樣的「驗簽章 → 背景處理 → 指令分流」
  - 把 reply / push / 下載語音 / loading 動畫換成「記錄下來」，不會真的呼叫 LINE
  - 語音用 macOS say 產生，再用 afconvert 轉成跟 LINE 一樣的 m4a
輸出：每一則 Bot 回覆（文字＋按鈕）和耗時，存到 docs/demo_rehearsal.md
"""
import asyncio
import base64
import hashlib
import hmac
import json
import shutil
import subprocess
import time
from datetime import datetime

import httpx

from line_bot import line_common as lc
from line_bot import meeting_bot as bot

RUN = datetime.now().strftime("%m%d%H%M%S")
USER = f"Udemo{RUN}"
FRIEND = f"Ufriend{RUN}"
GROUP = f"Cdemo{RUN}"
AUDIO_DIR = bot.ROOT / "tests" / "audio"
OUT = bot.ROOT / "docs" / "demo_rehearsal.md"

DEMO_AUDIO = ("今天是第四次專題會議。又台說 LINE Bot 的語音功能已經做完了。"
              "子琪負責 Word 報告，芷琳負責 PPT 和 Demo 影片，都要在十二月十四號前完成。"
              "我們決定星期日晚上八點線上彩排。")
GROUP_AUDIO = "籃球社開會。明傑負責借體育館，期限是星期五。我們決定下週六早上九點比賽。"

lines: list[str] = []
events_sent = {"n": 0}


def log(s: str = "") -> None:
    print(s, flush=True)
    lines.append(s)


def flex_lines(node, out, depth=0):
    """把 Flex 卡片展開成文字：文字照列，按鈕寫成 [按鈕]。"""
    if isinstance(node, dict):
        if node.get("type") == "text":
            deco = "~~" if node.get("decoration") == "line-through" else ""
            out.append(deco + node.get("text", "") + deco)
        elif node.get("type") == "button":
            a = node.get("action", {})
            out.append(f"[{a.get('label')}]（{a.get('type')}：{a.get('data') or a.get('text')}）")
        elif node.get("type") == "box" and node.get("action"):
            a = node["action"]
            inner = flex_lines({k: v for k, v in node.items() if k != "action"}, [], depth)
            out.append(" ".join(inner) + f" [{a.get('label')}]（{a.get('type')}：{a.get('data') or a.get('text')}）")
            return out
        elif node.get("type") == "separator":
            out.append("────")
        elif node.get("type") == "bubble":
            out.append("┌─ 卡片 ─────")
            for k in ("header", "body", "footer"):
                if k in node:
                    flex_lines(node[k], out, depth)
            out.append("└───────────")
            return out
        for c in node.get("contents", []) if isinstance(node.get("contents"), list) else []:
            flex_lines(c, out, depth + 1)
    return out


def show(kind: str, to: str, out, dt: float) -> None:
    msgs = lc.line.to_messages(out)
    log(f"\n**🤖 Bot {kind}**（{dt:.1f}s，{len(msgs)} 則）")
    for m in msgs:
        if getattr(m, "alt_text", None):
            log(f"（Flex 卡片，通知文字：{m.alt_text[:60]}…）\n```\n" + "\n".join(flex_lines(m.contents.to_dict(), [])) + "\n```")
        else:
            log("```\n" + m.text + "\n```")
    q = msgs[-1].quick_reply
    if q:
        log("按鈕：" + "｜".join(f"`{i.action.label}`" + (f"(postback)" if i.action.type == "postback" else
                                 "(日期選擇器)" if i.action.type == "datetimepicker" else "") for i in q.items))


# ---------------------------------------------------------------- 把呼叫 LINE 的動作換成記錄
T0 = {"t": time.time()}
records: list[dict] = []


async def fake_reply(token, out):
    records.append({"kind": "reply", "out": out})
    show("reply", token, out, time.time() - T0["t"])


async def fake_push(to, out):
    records.append({"kind": "push", "to": to, "out": out})
    show(f"push → {'群組' if to.startswith('C') else '一對一'}", to, out, time.time() - T0["t"])


async def fake_loading(user_id, seconds=20):
    log(f"（⏳ loading 動畫 {seconds} 秒）")


DOWNLOADS: dict[str, str] = {}


async def fake_download(message_id, suffix):
    src = DOWNLOADS[message_id]
    lc.TMP_DIR.mkdir(parents=True, exist_ok=True)
    dst = lc.TMP_DIR / f"sim_{message_id}{suffix}"
    shutil.copy(src, dst)
    return dst


NAMES = {}


async def fake_display_name(ctx):
    return NAMES.get(ctx.user_id)


lc.line.reply, lc.line.push = fake_reply, fake_push
lc.line.display_name = fake_display_name
lc.line.loading, lc.line.download = fake_loading, fake_download


# ---------------------------------------------------------------- 產生事件
def source(kind: str, uid: str = USER) -> dict:
    return {"type": "user", "userId": uid} if kind == "user" else {"type": "group", "groupId": GROUP, "userId": uid}


def base(kind: str, uid: str = USER) -> dict:
    events_sent["n"] += 1
    return {"mode": "active", "timestamp": int(time.time() * 1000), "source": source(kind, uid),
            "webhookEventId": f"ev{events_sent['n']}", "deliveryContext": {"isRedelivery": False},
            "replyToken": f"tok{events_sent['n']}"}


def text_event(text: str, kind="user", uid=USER, mention_self_len: int | None = None) -> dict:
    msg = {"type": "text", "id": f"m{events_sent['n']}", "quoteToken": "q", "text": text}
    if mention_self_len:
        msg["mention"] = {"mentionees": [{"type": "user", "index": 0, "length": mention_self_len, "isSelf": True}]}
    return {**base(kind, uid), "type": "message", "message": msg}


def audio_event(path, seconds: float, kind="user", uid=USER) -> dict:
    e = base(kind, uid)
    mid = f"a{events_sent['n']}"
    DOWNLOADS[mid] = str(path)
    return {**e, "type": "message", "message": {"type": "audio", "id": mid, "duration": int(seconds * 1000),
                                                 "contentProvider": {"type": "line"}}}


def file_event(path, name: str, kind="user", uid=USER) -> dict:
    e = base(kind, uid)
    mid = f"f{events_sent['n']}"
    DOWNLOADS[mid] = str(path)
    return {**e, "type": "message", "message": {"type": "file", "id": mid, "fileName": name, "fileSize": 1000}}


def postback_event(data: dict, params: dict | None = None, kind="user", uid=USER) -> dict:
    from urllib.parse import urlencode
    pbk = {"data": urlencode(data)}
    if params:
        pbk["params"] = params
    return {**base(kind, uid), "type": "postback", "postback": pbk}


def tid_of(space: str, keyword: str) -> str:
    for no, _f, _i, t, _m in bot.all_tasks(space):
        if keyword in t.get("task", "") and t.get("status") != "已完成":
            return t["id"]
    raise LookupError(keyword)


def join_event() -> dict:
    e = base("group")
    e["source"] = {"type": "group", "groupId": GROUP}
    return {**e, "type": "join"}


def follow_event() -> dict:
    return {**base("user"), "type": "follow", "follow": {"isUnblocked": False}}


async def send(client, ev: dict, label: str):
    body = json.dumps({"destination": "Ubot", "events": [ev]}, ensure_ascii=False)
    sig = base64.b64encode(hmac.new(lc.LINE_CHANNEL_SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode()
    who = "👥 群組" if ev["source"]["type"] == "group" else "👤 一對一"
    log(f"\n---\n### {who}｜{label}")
    T0["t"] = time.time()
    r = await client.post("/callback", content=body.encode(),
                          headers={"X-Line-Signature": sig, "Content-Type": "application/json"})
    if r.status_code != 200:
        log(f"⚠ webhook 回 {r.status_code}")
    return r


async def wait_queue():
    await bot.queue.join()


def make_audio(name: str, text: str):
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    aiff, m4a = AUDIO_DIR / f"{name}.aiff", AUDIO_DIR / f"{name}.m4a"
    subprocess.run(["say", "-v", "Meijia", text, "-o", str(aiff)], check=True)
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(aiff), str(m4a)], check=True)
    return m4a, bot.audio_seconds(m4a)


async def main():
    log(f"# Demo 彩排紀錄（{datetime.now():%Y-%m-%d %H:%M}，模擬 LINE，沒有實際推播）")
    demo_m4a, demo_s = make_audio("demo", DEMO_AUDIO)
    group_m4a, group_s = make_audio("demo_group", GROUP_AUDIO)
    silent = AUDIO_DIR / "silent.m4a"
    subprocess.run(["say", "-v", "Meijia", "[[slnc 3000]]", "-o", str(AUDIO_DIR / "silent.aiff")], check=True)
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(AUDIO_DIR / "silent.aiff"), str(silent)], check=True)
    log(f"Demo 錄音 {demo_s:.1f} 秒；群組錄音 {group_s:.1f} 秒")
    NAMES.update({USER: "芷琳", FRIEND: "子琪"})

    await bot.start_worker()
    transport = httpx.ASGITransport(app=bot.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bot") as c:
        log("\n## 一、Demo 主流程（一對一）")
        await send(c, follow_event(), "加好友")
        await send(c, text_event("說明"), "點「ℹ️ 說明」")
        await send(c, text_event("紀錄：12/10 第三次會議。又台負責 LINE Bot 語音功能，期限 12/12。"
                                 "子琪負責簡報初稿，期限 12/11。芷琳負責 RAG 測試，期限 12/11。決定用 LINE 當 Demo 介面。"),
                   "事先建立上一次會議（紀錄：）")
        await send(c, audio_event(demo_m4a, demo_s), "傳 Demo 語音")
        await wait_queue()
        await send(c, text_event("待辦"), "點「📋 待辦」（待辦卡片）")
        await send(c, postback_event({"act": "done", "tid": tid_of(USER, "簡報初稿")}), "卡片上按「✅ 完成」（子琪簡報初稿）")
        tid = tid_of(USER, "Word")
        await send(c, postback_event({"act": "edit", "tid": tid}), "卡片上按「✏️ 修改」（Word 報告）")
        await send(c, postback_event({"act": "owner_menu", "tid": tid}), "按「👤 負責人」")
        await send(c, postback_event({"act": "owner", "tid": tid, "v": "陳芷琳"}), "選「👤 陳芷琳」")
        await send(c, postback_event({"act": "deadline", "tid": tid}, {"date": "2026-12-15"}), "日期選擇器選 12/15")
        await send(c, postback_event({"act": "content", "tid": tid}), "按「📝 內容」")
        await send(c, text_event("完成 Word 期末報告（含測試紀錄）"), "打字輸入新內容")
        await send(c, postback_event({"act": "status_menu", "tid": tid}), "按「🔄 狀態」")
        await send(c, postback_event({"act": "status", "tid": tid, "v": "進行中"}), "選「進行中」")
        await send(c, text_event("逐字稿"), "點「📄 逐字稿」")
        await send(c, text_event("更多"), "點「☰ 更多」")
        await send(c, text_event("查詢過去會議"), "點「🔍 查詢過去會議」")
        await send(c, text_event("誰負責哪些工作？"), "點「誰負責哪些工作？」")
        await send(c, text_event("Demo 要在什麼時候彩排？"), "打字問問題")
        await send(c, text_event("待辦追蹤"), "點「🔁 上次待辦完成了嗎」")

        log("\n## 二、其他功能")
        await send(c, text_event("最新會議"), "點「📝 最新會議」")
        await send(c, text_event("會議列表"), "點「🗂️ 會議列表」")
        await send(c, text_event("修改"), "點「✏️ 修改說明」")
        tid2 = tid_of(USER, "RAG")
        await send(c, postback_event({"act": "del_ask", "tid": tid2}), "按「🗑️ 刪除」（RAG 測試）")
        await send(c, postback_event({"act": "del", "tid": tid2}), "按「🗑️ 確定刪除」")
        await send(c, postback_event({"act": "done", "tid": tid2}), "舊卡片上按已刪除那項的「完成」（應該說已不存在）")
        await send(c, text_event("成員"), "點「👥 成員」")
        await send(c, audio_event(demo_m4a, demo_s), "同一段語音再傳一次（防重複）")
        await wait_queue()

        log("\n## 三、群組")
        await send(c, join_event(), "Bot 被加進群組")
        await send(c, text_event("待辦", "group"), "群組點「📋 待辦」（應該看不到一對一的資料）")
        await send(c, audio_event(group_m4a, group_s, "group"), "群組傳語音")
        await wait_queue()
        await send(c, text_event("@NLP小幫手 誰負責借場地", "group", mention_self_len=7), "群組 @Bot 問問題")
        await send(c, text_event("好喔", "group"), "群組一般聊天（不該回）")
        await send(c, text_event("問 又台負責什麼", "group"), "群組問一對一的內容（應該查不到）")
        await send(c, text_event("誰負責借場地？"), "一對一問群組的內容（應該查不到）")

        log("\n## 三之二、群組體驗（G1–G4、G6）")
        await send(c, text_event("@NLP小幫手", "group", mention_self_len=7), "群組只 @Bot（應該叫出選單卡）")
        await send(c, postback_event({"act": "hint_record"}, kind="group"), "教學卡按「📝 打字紀錄」")
        await send(c, text_event("目前的代辦", "group"), "群組打「目前的代辦」（口語）")
        await send(c, text_event("紀錄：今天決定芷琳負責把 LINE Bot 實作完成，又台負責處理 Word 檔。", "group"),
                   "芷琳：紀錄（今天第二則，應該併入群組語音那場）")
        await send(c, text_event("紀錄：子琪負責測試 LINE Bot 並回報問題，芷琳負責 Debug。", "group", FRIEND),
                   "子琪：再補充一則紀錄（應該繼續併入）")
        mid = bot.list_meeting_files(GROUP)[0].stem
        await send(c, postback_event({"act": "plain", "mid": mid}, kind="group"), "按卡片「📋 文字版」")
        await send(c, postback_event({"act": "split", "mid": mid}, kind="group", uid=FRIEND), "子琪按「↩️ 拆成新會議」")
        await send(c, postback_event({"act": "done", "tid": tid_of(GROUP, "測試")}, kind="group", uid=FRIEND),
                   "子琪在卡片上按「✅ 完成」")
        tidg = tid_of(GROUP, "Debug")
        await send(c, postback_event({"act": "owner", "tid": tidg, "v": "陳又台"}, kind="group", uid=FRIEND),
                   "子琪把 Debug 改給又台")
        await send(c, text_event("會議紀錄給我看", "group"), "群組打「會議紀錄給我看」（口語）")
        await send(c, text_event("我還沒做待辦的部分啦", "group"), "群組聊天提到待辦（不該回）")

        log("\n## 四、錯誤與邊界情況")
        await send(c, file_event(demo_m4a, "報告.pdf"), "傳 PDF")
        await send(c, file_event(demo_m4a, "會議錄音.m4a"), "傳 m4a 檔案")
        await wait_queue()
        await send(c, audio_event(silent, 3), "傳 3 秒靜音")
        await wait_queue()
        await send(c, text_event("紀錄"), "紀錄：沒有內容")
        await send(c, text_event("完成 99"), "完成不存在的編號")
        await send(c, text_event("改期限 2"), "改期限沒給日期")
        await send(c, text_event("確定刪除"), "沒有先按刪除就按確定")
        await send(c, text_event("你好"), "打招呼")
        await send(c, text_event("今天天氣如何？"), "問跟會議無關的問題")

    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n📄 已存到 {OUT.relative_to(bot.ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
