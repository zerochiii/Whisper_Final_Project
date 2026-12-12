# AI 會議助手 LINE Bot（NLP 期末專題）

把人工智慧導論期末專題的會議助手（faster-whisper → Gemini → Chroma RAG）接上 LINE。
傳語音就能得到會議紀錄，還能查過去的會議、管理待辦。

## 功能

| 操作 | 說明 | 回覆方式 |
|---|---|---|
| 傳**語音訊息**或**音檔**（.m4a／.mp3／.wav） | 轉逐字稿 → 整理摘要、決議、待辦 → 存進知識庫 → 推播**會議紀錄卡** | 先 reply「收到」，完成後 **push** |
| `紀錄：今天決定…` | 不用錄音，直接把文字當會議內容整理 | reply |
| 直接問問題（群組裡要 @Bot、「問」開頭或「？」結尾） | RAG 只查**這個聊天室**的會議紀錄 | reply |
| 📝 最新會議／🗂️ 會議列表 | 最近一次的完整紀錄／最近 5 次會議 | reply |
| 📋 待辦 | **待辦卡片**：每項有「✅ 完成」「✏️ 修改」按鈕 | reply |
| ✏️ 修改（卡片按鈕） | 選 👤 負責人（成員按鈕）、📅 期限（日期選擇器）、📝 內容（打字）、🔄 狀態、🗑️ 刪除，不用記指令 | reply |
| 📄 逐字稿 | 最新一次會議的原文，核對有沒有聽錯 | reply |
| 🔁 上次待辦完成了嗎（`待辦追蹤`） | 比對最近兩次會議：已完成、未完成、無法判斷、新增 | reply |
| ✏️ 修改 | `完成 3`、`改負責人 3 吳子琪`、`改期限 3 12/14`、`改內容 3 …`、`新增待辦 陳芷琳 錄影片 12/14`、`刪除待辦 3`、`改標題 …`、`改日期 12/10`、`刪除上一筆` | reply |
| 👥 成員 | `成員：陳又台、陳芷琳、吳子琪`，讓錄音的人名比較不會聽錯 | reply |

每個群組、每個人的會議紀錄（`data/<space_id>/`）和知識庫（Chroma 的 `space_id`）都分開；Streamlit 網頁版用 `web`。

## 啟動

```bash
cd ~/NLP/final && source .venv/bin/activate && cd Whisper_Final_Project
pip install -r line_bot/requirements_line.txt      # 第一次
cp .env.example .env                                # 第一次，填 GEMINI_API_KEY 和 LINE 兩把金鑰

python -m line_bot.meeting_bot                      # 終端機 A（port 讀 .env 的 BOT_PORT，預設 8000）
ngrok http --url=你的固定網域.ngrok-free.dev 8000    # 終端機 B
```

LINE Developers → Messaging API → Webhook URL 填 `https://你的網域/callback` → Verify → 打開 Use webhook。
完整步驟和常見錯誤見 [`docs/部署流程.md`](../docs/部署流程.md)。

## 檔案

| 檔案 | 說明 |
|---|---|
| `line_common.py` | LINE 骨架：簽章驗證、背景處理、reply／push、下載語音、按鈕、群組判斷（**改寫自 NLP 第 13 週 `week13_common.py`**） |
| `meeting_bot.py` | 主程式：指令、轉錄佇列、分析、修改待辦（含卡片按鈕的 postback）、待辦追蹤 |
| `cards.py` | Flex 卡片（會議紀錄卡、待辦卡） |
| `requirements_line.txt` | 套件清單 |

沿用的模組：`transcribe.py`、`analyze_meeting.py`、`memory_store.py`／`rag_query.py`（RAG，張瀧予）。

## 環境變數（.env）

| 變數 | 預設 | 說明 |
|---|---|---|
| `GEMINI_API_KEY` | — | 必填 |
| `LINE_CHANNEL_SECRET`、`LINE_CHANNEL_ACCESS_TOKEN` | — | 必填 |
| `BOT_PORT` | 8000 | ngrok 要轉到同一個 port |
| `WHISPER_MODEL` | medium | 本人錄音實測比 small 準很多；第一次要下載約 1.5 GB |
| `WHISPER_DEVICE` | mps | Apple 晶片加速（medium 21 秒錄音：CPU 12.4 秒 → MPS 5.5 秒），失敗自動改 CPU；非 Mac 設 `cpu` |
| `RAG_K` | 8 | 問答時取幾筆相關資料 |
| `MEETING_MEMBERS` | 陳又台、陳芷琳、吳子琪 | 沒用「成員：」設定時的預設成員 |

## 測試

```bash
python -m tests.test_offline     # 不經過 LINE 跑完整流程，結果存到 docs/test_offline_result.txt
python -m tests.demo_sim         # Demo 彩排：模擬 LINE 事件（簽章、一對一、群組、錯誤情況），不用推播額度
                                 # 每一則回覆和按鈕存到 docs/demo_rehearsal.md
```
