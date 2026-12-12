"""用 LINE 官方的驗證 API 檢查所有 Flex 卡片格式（NLP 期末專題新增）。

    cd Whisper_Final_Project
    python -m tests.validate_cards

只驗證、不送出：不會出現在任何聊天室，不用推播額度，也不會呼叫 Gemini。
卡片的資料用 data/ 裡現有的會議；沒有的話用內建的範例。
"""
import asyncio
import sys

from linebot.v3.messaging import AsyncApiClient, AsyncMessagingApi, ValidateMessageRequest

from line_bot import cards
from line_bot import meeting_bot as bot
from line_bot.line_common import line, line_config

SAMPLE = {"meeting_title": "第四次專題會議", "meeting_date": "2026-12-13", "source": "audio",
          "one_sentence_summary": "確認語音功能完成，分配 Word 與簡報。", "contributors": ["芷琳", "子琪"],
          "decisions": [{"decision": "星期日晚上八點線上練習"}], "_id": "meeting_sample",
          "tasks": [{"owner": "吳子琪", "task": "Word 報告", "deadline": "2026-12-14", "status": "進行中", "id": "a1"},
                    {"owner": "陳芷琳", "task": "簡報跟 Demo 影片", "deadline": None, "status": "未開始", "id": "a2"},
                    {"owner": "陳又台", "task": "LINE Bot 語音功能", "deadline": "2026-12-10", "status": "已完成", "id": "a3"},
                    {"owner": "明傑", "task": "借體育館", "deadline": "星期五", "status": "待確認", "id": "a4"}]}


def samples():
    numbered = list(enumerate(SAMPLE["tasks"], 1))
    many = [(i, {**SAMPLE["tasks"][i % 4], "id": f"x{i}"}) for i in range(1, 15)]   # 14 項 → 多張卡片
    groups = {"已完成": [(SAMPLE["tasks"][2], "又台說已經做完了")], "未完成": [(SAMPLE["tasks"][0], "還在寫")],
              "無法判斷": [(SAMPLE["tasks"][1], "本次會議沒有提到")]}
    yield "會議紀錄卡", line.to_messages(([cards.record_card(SAMPLE, numbered, True)], bot.AFTER_RECORD))
    yield "會議紀錄卡（14 項待辦，多張）", line.to_messages([cards.record_card(SAMPLE, many, False)])
    yield "待辦卡", line.to_messages(([cards.todo_card([(n, t, SAMPLE) for n, t in numbered if t["status"] != "已完成"], 1)],
                                     bot.AFTER_TODO))
    yield "待辦卡（全部完成）", line.to_messages([cards.todo_card([], 4)])
    yield "待辦追蹤卡", line.to_messages([cards.follow_card(SAMPLE, SAMPLE, groups, [SAMPLE["tasks"][3]])])
    yield "處理中小卡", line.to_messages([cards.processing_card("語音訊息", "21 秒", "約 20 秒", 2)])
    yield "教學卡（群組）", line.to_messages(bot.help_reply(bot.Ctx("group", "u", "g")))
    for space in [d.name for d in sorted(bot.DATA_DIR.glob("U*")) + sorted(bot.DATA_DIR.glob("C9*"))][:2]:
        files = bot.list_meeting_files(space)
        if files:
            yield f"真實資料：{space[:8]}… 最新會議", line.to_messages(bot.record_reply(space, files[0]))
            out = bot.todos_card_reply(space)
            if not isinstance(out, str) and not isinstance(out[0], str):
                yield f"真實資料：{space[:8]}… 待辦", line.to_messages(out)


async def main() -> int:
    api = AsyncMessagingApi(AsyncApiClient(line_config()))
    bad = 0
    for name, msgs in samples():
        try:
            await api.validate_push(ValidateMessageRequest(messages=msgs))
            print(f"✅ {name}")
        except Exception as e:
            bad += 1
            body = getattr(e, "body", "") or str(e)
            print(f"❌ {name}\n   {str(body)[:600]}")
    print(f"\n{'全部通過' if not bad else f'{bad} 個沒通過'}")
    return bad


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
