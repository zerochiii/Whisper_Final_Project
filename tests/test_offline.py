"""離線測試（NLP 期末專題新增）：不經過 LINE，直接呼叫 Bot 的核心函式跑完整流程。

    cd Whisper_Final_Project
    python -m tests.test_offline

流程：macOS say 產生中文模擬會議 → afconvert 轉成 LINE 語音一樣的 m4a
     → 轉錄 → Gemini 分析 → 存 JSON → 加入知識庫（space A）→ RAG 查詢
     → space B 用「紀錄：」文字建立另一場會議 → 檢查 A、B 互相查不到
每一段的秒數存到 docs/test_offline_result.txt。
"""
import subprocess
import time
from datetime import datetime

from line_bot import meeting_bot as bot

AUDIO_DIR = bot.ROOT / "tests" / "audio"
RESULT = bot.ROOT / "docs" / "test_offline_result.txt"
# 每次測試用新的 space，避免前幾次測試存進去的重複資料把檢索結果擠掉
RUN = datetime.now().strftime("%m%d_%H%M%S")
SPACE_A = f"test_A_{RUN}"
SPACE_B = f"test_B_{RUN}"

MEETING_A = ("大家好，現在開始期末專題第三次會議。今天日期是十二月十號。"
             "首先，陳又台負責 LINE Bot 的語音轉錄功能，期限是十二月十二號。"
             "陳芷琳負責 Gemini 摘要的提示詞和知識庫查詢，期限是十二月十一號。"
             "吳子琪負責簡報和 Demo 影片，期限是十二月十三號。"
             "最後我們決議：Demo 當天如果網路不穩，就改用紀錄指令貼文字來展示。"
             "今天的會議到這裡結束。")
MEETING_B = ("紀錄：今天籃球社開會，決定下週六早上九點在體育館舉辦友誼賽，"
             "王小明負責借場地，期限是本週五；李小華負責準備飲料。")

log_lines: list[str] = []


def log(msg: str) -> None:
    print(msg, flush=True)
    log_lines.append(msg)


def make_audio() -> tuple:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    aiff, m4a = AUDIO_DIR / "test.aiff", AUDIO_DIR / "test.m4a"
    subprocess.run(["say", "-v", "Meijia", MEETING_A, "-o", str(aiff)], check=True)
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(aiff), str(m4a)], check=True)
    return m4a, bot.audio_seconds(m4a)


def main():
    log(f"# 離線測試結果（{datetime.now():%Y-%m-%d %H:%M}，Whisper 模型 {bot.WHISPER_MODEL}，{bot.WHISPER_DEVICE} + int8）")
    times = {}

    t0 = time.time()
    m4a, secs = make_audio()
    times["產生音檔"] = time.time() - t0
    log(f"音檔：{m4a.name}，長度 {secs:.1f} 秒，{m4a.stat().st_size / 1024:.0f} KB")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    t0 = time.time()
    transcript = bot.transcribe_file(m4a, SPACE_A, stamp)
    times["轉錄"] = time.time() - t0
    log(f"\n## 逐字稿（{len(transcript)} 字）\n{transcript.strip()}")

    record, path, t = bot.process_transcript(SPACE_A, transcript, "audio", stamp)
    times["Gemini 分析"], times["存庫（embedding）"] = t["分析"], t["存庫"]
    log(f"\n## LINE 會收到的會議紀錄（space A）\n{bot.format_record(record)}")

    t0 = time.time()
    rec_b, _, _ = bot.process_transcript(SPACE_B, bot.RECORD_RE.sub("", MEETING_B, count=1), "text")
    times["space B 紀錄：文字分析＋存庫"] = time.time() - t0
    log(f"\n## space B（紀錄：文字）標題：{rec_b.meeting_title}")

    checks = []
    for label, space, q, should, should_not in [
        ("A 查自己的待辦", SPACE_A, "陳芷琳負責什麼？期限是什麼時候？", "提示詞", "籃球"),
        ("A 查決議", SPACE_A, "Demo 網路不穩的話要怎麼辦？", "文字", "籃球"),
        ("A 查 B 的內容", SPACE_A, "誰負責借場地？", None, "王小明"),
        ("B 查 A 的內容", SPACE_B, "陳又台負責什麼？", None, "語音轉錄"),
    ]:
        t0 = time.time()
        ans = bot.ask(space, q)
        dt = time.time() - t0
        ok = (should is None or should in ans) and should_not not in ans
        checks.append(ok)
        times[f"查詢：{label}"] = dt
        log(f"\n[{'通過' if ok else '失敗'}] {label}（{dt:.1f}s）\n問：{q}\n答：{ans.strip()[:200]}")

    log(f"\n## 待辦指令（space A）\n{bot.todos_text(SPACE_A)}")
    log(f"\n## 會議列表（space B）\n{bot.meetings_text(SPACE_B)}")

    log("\n## 各段耗時")
    for k, v in times.items():
        log(f"- {k}：{v:.1f} 秒")
    log(f"- 語音完整流程（轉錄＋分析＋存庫）：{times['轉錄'] + times['Gemini 分析'] + times['存庫（embedding）']:.1f} 秒")
    log(f"- 轉錄速度比（轉錄秒數 ÷ 音檔秒數）：{times['轉錄'] / secs:.2f}")
    log(f"\n知識庫隔離與查詢檢查：{sum(checks)}/{len(checks)} 通過")

    RESULT.parent.mkdir(exist_ok=True)
    RESULT.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    print(f"\n📄 已存到 {RESULT.relative_to(bot.ROOT)}")


if __name__ == "__main__":
    main()
