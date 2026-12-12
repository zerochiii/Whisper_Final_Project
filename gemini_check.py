"""檢查 Gemini API：金鑰有沒有設定、帳號能用哪些模型、指定模型實際能不能呼叫。

    python gemini_check.py            # 在有 .env（GEMINI_API_KEY）的資料夾執行

只印出金鑰「有沒有設定、長度」，不會印出金鑰本身；錯誤訊息裡若出現金鑰也會被遮掉。
"""
import os
import time

from dotenv import load_dotenv
from google import genai
from google.genai import errors

load_dotenv()
KEY = os.getenv("GEMINI_API_KEY", "")
CHAT_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash"]
EMBED_MODEL = "gemini-embedding-001"


def safe(text) -> str:
    text = str(text)
    return text.replace(KEY, "***") if KEY else text


def main():
    print(f"GEMINI_API_KEY：{'✅ 已設定' if KEY else '❌ 未設定'}，長度 {len(KEY)}")
    if not KEY:
        return
    client = genai.Client(api_key=KEY)

    print("\n== 帳號可用的 flash-lite／embedding 模型 ==")
    try:
        names = sorted(m.name.removeprefix("models/") for m in client.models.list())
        for n in names:
            if "flash-lite" in n or "embedding" in n:
                print("  ", n)
        print(f"   （共 {len(names)} 個模型）")
    except errors.APIError as e:
        print("   ❌ 無法列出模型：", e.code, e.status, safe(e.message))

    print("\n== 實際呼叫 generate_content ==")
    for model in CHAT_MODELS:
        t0 = time.time()
        try:
            r = client.models.generate_content(model=model, contents="用繁體中文回一句話：你好")
            print(f"✅ {model}：{time.time() - t0:.1f}s → {safe((r.text or '').strip())[:40]}")
        except errors.APIError as e:
            print(f"❌ {model}：{time.time() - t0:.1f}s → {e.code} {e.status} {safe(e.message)[:150]}")
        except Exception as e:
            print(f"❌ {model}：{type(e).__name__} {safe(e)[:150]}")

    print("\n== 實際呼叫 embed_content ==")
    t0 = time.time()
    try:
        r = client.models.embed_content(model=EMBED_MODEL, contents="會議紀錄測試")
        print(f"✅ {EMBED_MODEL}：{time.time() - t0:.1f}s，向量維度 {len(r.embeddings[0].values)}")
    except errors.APIError as e:
        print(f"❌ {EMBED_MODEL}：{e.code} {e.status} {safe(e.message)[:150]}")


if __name__ == "__main__":
    main()
