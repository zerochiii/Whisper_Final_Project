"""LINE Bot 共用骨架：讀 .env、驗簽章、背景處理、reply / push、下載語音檔。

來源：改寫自 NLP 第 13 週作業 week13_common.py（陳芷琳，1151 自然語言處理實務）。
沿用：.env 讀取、簽章驗證、「先回 200 再背景處理」、loading 動畫、split_for_line、ngrok 網址偵測。
本次修改（NLP 期末專題新增）：
  - 拿掉地端模型伺服器相關功能（llm_client、need_llm、History）：這個 Bot 用 Gemini
  - 處理語音訊息（AudioMessageContent）與檔案訊息（FileMessageContent，只收 .m4a/.mp3/.wav），
    用 AsyncMessagingApiBlob 下載成暫存檔
  - 新增 push()：轉錄要好幾分鐘，reply token 會過期，結果改用 Push 傳
  - 新增 Ctx：記錄訊息來自一對一或群組，決定 space_id（知識庫空間）與 push 對象
  - 新增 JoinEvent：被拉進群組時打招呼；群組裡看不懂的訊息（貼圖、圖片）不回覆，避免洗版
  - 快捷按鈕（Quick Reply）：每則 reply / push 的最後一則自動帶上 default_quick；
    handler 也可以回傳 (內容, 按鈕) 換成專屬按鈕。按鈕可以是 (文字, 送出的文字) 或 postback／日期選擇器動作
  - Flex 卡片、Postback 事件（按鈕在背景送資料，聊天室不會多出一則指令文字）
  - 取得傳訊息的人的 LINE 暱稱（群組用群組成員 API），讓 Bot 能說「芷琳 完成了…」
"""

import os
import time
import pathlib
import uuid
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parent.parent      # Whisper_Final_Project/


# ---------------------------------------------------------------- .env
def load_env(path: pathlib.Path = ROOT / ".env") -> None:
    """讀專案根目錄的 .env（KEY=VALUE 一行一個）。已經設定的環境變數不會被覆蓋。"""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

LINE_CHANNEL_SECRET = os.environ.get("LINE_CHANNEL_SECRET", "")
LINE_CHANNEL_ACCESS_TOKEN = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")
LINE_API_HOST = os.environ.get("LINE_API_HOST", "")     # 只有離線測試會用到，平常不要設
BOT_PORT = int(os.environ.get("BOT_PORT", "8000"))

AUDIO_EXTS = {".m4a", ".mp3", ".wav"}
TMP_DIR = ROOT / "data" / "_tmp"


# ---------------------------------------------------------------- 小工具
def banner(title: str) -> None:
    print("\n" + "=" * 64 + f"\n  {title}\n" + "=" * 64, flush=True)


def mask(s: str, keep: int = 4) -> str:
    return "（沒有設定）" if not s else s[:keep] + "…" + f"（共 {len(s)} 字）"


def split_for_line(text: str, limit: int = 1000, max_msgs: int = 5) -> list[str]:
    """LINE 一則文字最多 5000 字、一次最多 5 則。太長就切開，手機上比較好讀。"""
    text = (text or "").strip() or "（沒有內容）"
    parts = [text[i:i + limit] for i in range(0, len(text), limit)]
    return parts[:max_msgs]


def ngrok_url() -> str | None:
    """ngrok 開著的話，從它的本機 API（http://127.0.0.1:4040）讀出公開網址。"""
    import httpx
    try:
        r = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=2)
        for t in r.json().get("tunnels", []):
            if t.get("public_url", "").startswith("https://"):
                return t["public_url"]
    except Exception:
        return None
    return None


def need_line_keys() -> None:
    miss = [k for k, v in [("LINE_CHANNEL_SECRET", LINE_CHANNEL_SECRET),
                           ("LINE_CHANNEL_ACCESS_TOKEN", LINE_CHANNEL_ACCESS_TOKEN)] if not v]
    if miss:
        raise SystemExit("❌ .env 裡少了：" + "、".join(miss) + "（請到 LINE Developers 複製後貼進專案根目錄的 .env）")


def line_config():
    from linebot.v3.messaging import Configuration
    kw = {"access_token": LINE_CHANNEL_ACCESS_TOKEN}
    if LINE_API_HOST:
        kw["host"] = LINE_API_HOST
    return Configuration(**kw)


# ---------------------------------------------------------------- 訊息來源
@dataclass
class Ctx:
    """一則訊息的來源。space_id = 知識庫空間 = push 對象（群組 ID、聊天室 ID 或使用者 ID）。"""
    source_type: str            # "user"（一對一）/ "group" / "room"
    user_id: str | None
    space_id: str
    mentioned: bool = False     # 群組裡有沒有 @ 到 Bot
    name: str | None = None     # 傳訊息的人的 LINE 暱稱（拿不到就是 None）

    @property
    def is_group(self) -> bool:
        return self.source_type != "user"

    @property
    def short(self) -> str:
        return f"{self.source_type}:{self.space_id[:8]}…"


def ctx_from(event) -> Ctx:
    src = event.source
    if src.type == "group":
        space = src.group_id
    elif src.type == "room":
        space = src.room_id
    else:
        space = src.user_id
    return Ctx(src.type, getattr(src, "user_id", None), space)


def strip_self_mention(msg) -> tuple[str, bool]:
    """群組訊息裡有 @Bot 的話，把那段 @名字 拿掉，回傳 (剩下的文字, 有沒有 @Bot)。
    LINE 的 index／length 是用 UTF-16 算的，所以照 UTF-16 切（有 emoji 時才不會切錯）。"""
    text = msg.text
    mentionees = (msg.mention.mentionees if getattr(msg, "mention", None) else None) or []
    selfs = [m for m in mentionees if getattr(m, "is_self", False)]
    if not selfs:
        return text, False
    u16 = text.encode("utf-16-le")
    for m in sorted(selfs, key=lambda m: m.index, reverse=True):
        u16 = u16[:m.index * 2] + u16[(m.index + m.length) * 2:]
    return u16.decode("utf-16-le").strip(), True


# ---------------------------------------------------------------- LINE API（reply / push / 下載）
class LineClient:
    """AsyncApiClient 一定要在伺服器跑起來之後才能建立（需要 event loop），所以第一次用到才建。"""

    def __init__(self):
        self._api = None
        self._blob = None
        self._names: dict[tuple, str | None] = {}            # (空間, 使用者) → 暱稱，查過就記住
        self.default_quick: list[tuple[str, str]] = []      # 每則訊息下面的快捷按鈕

    def api(self):
        if self._api is None:
            from linebot.v3.messaging import AsyncApiClient, AsyncMessagingApi
            self._api = AsyncMessagingApi(AsyncApiClient(line_config()))
        return self._api

    def blob(self):
        if self._blob is None:
            from linebot.v3.messaging import AsyncApiClient, AsyncMessagingApiBlob
            self._blob = AsyncMessagingApiBlob(AsyncApiClient(line_config()))
        return self._blob

    @staticmethod
    def quick_item(b):
        """快捷按鈕：(文字, 送出的文字) → 傳文字；或直接給 PostbackAction／DatetimePickerAction。"""
        from linebot.v3.messaging import QuickReplyItem, MessageAction
        if isinstance(b, tuple):
            label, text = b
            b = MessageAction(label=label if len(label) <= 20 else label[:19] + "…", text=text)
        return QuickReplyItem(action=b)

    def to_messages(self, out) -> list:
        """str → 切成最多 5 則；(內容, 按鈕) → 用指定按鈕；最後一則（文字或 Flex 卡片）加上快捷按鈕。"""
        from linebot.v3.messaging import TextMessage, QuickReply
        quick = self.default_quick
        if isinstance(out, tuple):
            out, quick = out
        if isinstance(out, str):
            msgs = [TextMessage(text=t) for t in split_for_line(out)]
        else:
            msgs = [TextMessage(text=x) if isinstance(x, str) else x for x in out][:5]
        if quick and hasattr(msgs[-1], "quick_reply"):
            msgs[-1].quick_reply = QuickReply(items=[self.quick_item(b) for b in quick[:13]])
        return msgs

    async def reply(self, token: str, out) -> None:
        from linebot.v3.messaging import ReplyMessageRequest
        await self.api().reply_message(ReplyMessageRequest(reply_token=token, messages=self.to_messages(out)))

    async def push(self, to: str, out) -> None:
        """主動推播（會用掉官方帳號每月的免費額度）。to：群組 ID 或使用者 ID。"""
        from linebot.v3.messaging import PushMessageRequest
        msgs = self.to_messages(out)
        await self.api().push_message(PushMessageRequest(to=to, messages=msgs))
        print(f"   推播內容：{preview(msgs)[:80]}", flush=True)
        print(f"📨 推播 {len(msgs)} 則 → {to[:8]}…", flush=True)

    async def display_name(self, ctx: "Ctx") -> str | None:
        """傳訊息的人的 LINE 暱稱：群組用 get_group_member_profile，一對一用 get_profile。"""
        if not ctx.user_id:
            return None
        key = (ctx.space_id, ctx.user_id)
        if key not in self._names:
            try:
                if ctx.source_type == "group":
                    r = await self.api().get_group_member_profile(ctx.space_id, ctx.user_id)
                elif ctx.source_type == "room":
                    r = await self.api().get_room_member_profile(ctx.space_id, ctx.user_id)
                else:
                    r = await self.api().get_profile(ctx.user_id)
                self._names[key] = r.display_name
            except Exception as e:
                print(f"   （取得暱稱失敗，不影響功能：{type(e).__name__}）", flush=True)
                self._names[key] = None
        return self._names[key]

    async def loading(self, user_id: str, seconds: int = 20) -> None:
        """「輸入中…」動畫：LINE 只支援一對一聊天，群組不能用。"""
        from linebot.v3.messaging import ShowLoadingAnimationRequest
        try:
            await self.api().show_loading_animation(
                ShowLoadingAnimationRequest(chat_id=user_id, loading_seconds=seconds))
        except Exception as e:
            print("   （loading 動畫失敗，不影響回覆）", type(e).__name__, flush=True)

    async def download(self, message_id: str, suffix: str) -> pathlib.Path:
        """下載語音／檔案訊息的內容，存成暫存檔。"""
        data = await self.blob().get_message_content(message_id)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        path = TMP_DIR / f"{int(time.time())}_{uuid.uuid4().hex[:6]}{suffix}"
        path.write_bytes(bytes(data))
        return path


line = LineClient()


# ---------------------------------------------------------------- FastAPI app
def preview(out) -> str:
    """log 用：把要送出的內容縮成一行。"""
    if isinstance(out, tuple):
        out = out[0]
    if isinstance(out, str):
        return out
    return " / ".join(x if isinstance(x, str) else getattr(x, "text", None) or getattr(x, "alt_text", None)
                      or type(x).__name__ for x in out)


def make_line_app(on_text, on_audio, title: str = "LINE Bot", on_follow=None, on_join=None,
                  on_startup=None, on_postback=None, loading_seconds: int = 20):
    """把「收 webhook → 驗簽章 → 背景處理 → 回覆」包成一個 FastAPI app。

    on_text(ctx, text)                       -> 要回覆的內容（str / list）；回傳 None 表示不回覆
    on_audio(ctx, path, duration_ms, name)   -> 要回覆的內容（通常是「收到，排隊中」）
    on_follow(ctx) / on_join(ctx)            -> 加好友／被拉進群組時的招呼
    on_startup()                             -> 伺服器啟動後執行（例如啟動轉錄佇列）
    on_postback(ctx, data: dict, params)     -> 按下 postback 按鈕／日期選擇器（data 已拆成 dict）
    """
    from contextlib import asynccontextmanager
    from fastapi import FastAPI, Request, BackgroundTasks, HTTPException
    from linebot.v3 import WebhookParser
    from linebot.v3.exceptions import InvalidSignatureError
    from linebot.v3.webhooks import (MessageEvent, TextMessageContent, AudioMessageContent,
                                     FileMessageContent, FollowEvent, JoinEvent, PostbackEvent)
    from urllib.parse import parse_qsl

    need_line_keys()
    parser = WebhookParser(LINE_CHANNEL_SECRET)

    @asynccontextmanager
    async def lifespan(_app):
        if on_startup:
            await on_startup()
        yield

    app = FastAPI(title=title, lifespan=lifespan)

    async def handle(event) -> None:
        t0 = time.time()
        token = getattr(event, "reply_token", None)
        try:
            ctx = ctx_from(event)
            if isinstance(event, (MessageEvent, PostbackEvent)):
                ctx.name = await line.display_name(ctx)
            if isinstance(event, FollowEvent):
                if on_follow:
                    await line.reply(token, await on_follow(ctx))
                return
            if isinstance(event, JoinEvent):
                print(f"\n👥 被加入 {ctx.short}", flush=True)
                if on_join:
                    await line.reply(token, await on_join(ctx))
                return
            if isinstance(event, PostbackEvent) and on_postback:
                data = dict(parse_qsl(event.postback.data))
                params = event.postback.params or {}
                print(f"\n🔘 {ctx.short} 按鈕：{data}{' ' + str(params) if params else ''}", flush=True)
                out = await on_postback(ctx, data, params)
                if out:
                    await line.reply(token, out)
                    print(f"📤 回覆（{time.time() - t0:.1f}s）：{preview(out)[:80]}", flush=True)
                return
            if not isinstance(event, MessageEvent):
                return

            msg = event.message
            if isinstance(msg, TextMessageContent):
                text, ctx.mentioned = strip_self_mention(msg)
                print(f"\n📩 {ctx.short} 文字{'（@Bot）' if ctx.mentioned else ''}：{msg.text[:60]}", flush=True)
                if not ctx.is_group:
                    await line.loading(ctx.space_id, loading_seconds)
                out = await on_text(ctx, text)
            elif isinstance(msg, (AudioMessageContent, FileMessageContent)):
                if isinstance(msg, FileMessageContent):
                    suffix = pathlib.Path(msg.file_name).suffix.lower()
                    name, duration = msg.file_name, None
                    if suffix not in AUDIO_EXTS:
                        print(f"\n📩 {ctx.short} 檔案（不支援）：{msg.file_name}", flush=True)
                        if not ctx.is_group:
                            await line.reply(token, "我只收 .m4a、.mp3、.wav 音檔喔！")
                        return
                else:
                    suffix, name, duration = ".m4a", "語音訊息", msg.duration
                print(f"\n📩 {ctx.short} {name}（{(duration or 0) / 1000:.0f} 秒）", flush=True)
                path = await line.download(msg.id, suffix)
                print(f"   ⬇️ 下載完成 {path.name}（{path.stat().st_size / 1024:.0f} KB，"
                      f"{time.time() - t0:.1f}s）", flush=True)
                out = await on_audio(ctx, path, duration, name)
            else:
                if not ctx.is_group:
                    out = "我看得懂文字、語音訊息和音檔（.m4a、.mp3、.wav）喔！"
                else:
                    return                       # 群組裡的貼圖、圖片不回，避免洗版
            if out:
                await line.reply(token, out)
                print(f"📤 回覆（{time.time() - t0:.1f}s）：{preview(out)[:80]}", flush=True)
        except Exception as e:
            print(f"❌ 處理訊息失敗：{type(e).__name__}: {e}", flush=True)
            if token:
                try:
                    await line.reply(token, f"抱歉，我這邊出錯了（{type(e).__name__}），請再試一次。")
                except Exception:
                    pass

    @app.get("/")
    async def home():
        return {"bot": title, "status": "running", "webhook": "/callback"}

    @app.post("/callback")
    async def callback(request: Request, background: BackgroundTasks):
        signature = request.headers.get("X-Line-Signature", "")
        body = (await request.body()).decode("utf-8")
        try:
            events = parser.parse(body, signature)
        except InvalidSignatureError:
            print("⚠ 簽章不對：Channel secret 填錯，或這不是 LINE 送來的請求", flush=True)
            raise HTTPException(status_code=400, detail="Invalid signature")
        for ev in events:                 # 先回 200 給 LINE，再慢慢處理
            background.add_task(handle, ev)
        return "OK"

    return app


def run_bot(app, title: str) -> None:
    import uvicorn
    banner(f"{title} 啟動中（http://127.0.0.1:{BOT_PORT}）")
    url = ngrok_url()
    if url:
        print(f"✅ 偵測到 ngrok：LINE 的 Webhook URL 請填 → {url}/callback")
    else:
        print(f"⚠ 還沒偵測到 ngrok。另開一個終端機執行：ngrok http {BOT_PORT}")
    print("   停止：按 Ctrl+C\n", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=BOT_PORT, log_level="warning")
