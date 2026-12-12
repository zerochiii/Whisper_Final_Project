"""LINE Flex 卡片（NLP 期末專題新增，U1／U3）：會議紀錄卡、待辦卡。

按鈕一律用 postback（U3）：按下去在背景送資料給 Bot，聊天室不會多出「完成 2」這種指令文字。
每項待辦用固定的 id（不是 #編號）指定，舊卡片上的按鈕在刪除其他待辦後也不會指錯。
"""
from urllib.parse import urlencode

from linebot.v3.messaging import FlexContainer, FlexMessage, PostbackAction, MessageAction

NAVY = "#1E3A5F"
GRAY = "#888888"
GREEN = "#06C755"
TASKS_PER_BUBBLE = 5


def pb(label: str, **data) -> dict:
    """postback 按鈕的 action（dict 形式，給 Flex 用）。"""
    return PostbackAction(label=label, data=urlencode(data)).to_dict()


def msg(label: str, text: str) -> dict:
    return MessageAction(label=label, text=text).to_dict()


def text(t: str, **kw) -> dict:
    return {"type": "text", "text": t or " ", "wrap": True, **kw}


def section(title: str) -> dict:
    return text(title, weight="bold", size="sm", color=NAVY, margin="lg")


def task_row(no, t: dict) -> dict:
    """一項待辦：內容＋期限狀態＋（未完成才有）完成／修改按鈕。"""
    done = t.get("status") == "已完成"
    rows = [
        text(f"#{no} {t.get('owner', '未指定')}：{t.get('task', '')}", size="sm",
             color=GRAY if done else "#111111", decoration="line-through" if done else "none"),
        text(f"期限 {t.get('deadline') or '未指定'}｜{t.get('status', '待確認')}", size="xxs", color=GRAY),
    ]
    if not done and t.get("id"):
        rows.append({"type": "box", "layout": "horizontal", "spacing": "sm", "margin": "sm", "contents": [
            {"type": "button", "style": "primary", "color": GREEN, "height": "sm", "action": pb("✅ 完成", act="done", tid=t["id"])},
            {"type": "button", "style": "secondary", "height": "sm", "action": pb("✏️ 修改", act="edit", tid=t["id"])},
        ]})
    return {"type": "box", "layout": "vertical", "margin": "md", "contents": rows}


def header(title: str, sub: str) -> dict:
    return {"type": "box", "layout": "vertical", "backgroundColor": NAVY, "paddingAll": "16px", "contents": [
        text(title, weight="bold", size="lg", color="#FFFFFF"),
        text(sub, size="xs", color="#C9D6E8", margin="sm")]}


def bubble(head: dict, body: list, footer: list | None = None) -> dict:
    b = {"type": "bubble", "size": "mega", "header": head,
         "body": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": body}}
    if footer:
        b["footer"] = {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": footer}
    return b


def flex(alt: str, bubbles: list[dict]) -> FlexMessage:
    contents = bubbles[0] if len(bubbles) == 1 else {"type": "carousel", "contents": bubbles[:12]}
    return FlexMessage(alt_text=alt[:400], contents=FlexContainer.from_dict(contents))


def record_card(m: dict, numbered: list[tuple[int, dict]], has_prev: bool) -> FlexMessage:
    """會議紀錄卡：摘要、決議、待辦（每項有完成／修改按鈕）。待辦多就分成好幾張左右滑。"""
    title = m.get("meeting_title") or "會議紀錄"
    sub = f"📅 {m.get('meeting_date') or '日期未指定'}｜{'🎙️ 語音' if m.get('source') == 'audio' else '📝 文字'}"
    body = [text(m.get("one_sentence_summary", ""), size="sm", color="#444444")]
    decisions = [d.get("decision", "") if isinstance(d, dict) else str(d) for d in m.get("decisions", [])]
    body += [{"type": "separator", "margin": "lg"}, section("📌 決議")]
    body += [text(f"・{d}", size="sm") for d in decisions] or [text("（沒有明確決議）", size="sm", color=GRAY)]
    footer = [{"type": "button", "style": "link", "height": "sm", "action": msg("📄 逐字稿", "逐字稿")}]
    if has_prev:
        footer.append({"type": "button", "style": "link", "height": "sm", "action": msg("🔁 上次待辦", "待辦追蹤")})

    first, rest = numbered[:TASKS_PER_BUBBLE], numbered[TASKS_PER_BUBBLE:]
    body += [{"type": "separator", "margin": "lg"}, section(f"✅ 待辦（{len(numbered)}）")]
    body += [task_row(no, t) for no, t in first] or [text("（沒有明確待辦）", size="sm", color=GRAY)]
    bubbles = [bubble(header(f"📝 {title}", sub), body, footer)]
    for i in range(0, len(rest), TASKS_PER_BUBBLE):
        chunk = rest[i:i + TASKS_PER_BUBBLE]
        bubbles.append(bubble(header("✅ 待辦（續）", title), [task_row(no, t) for no, t in chunk]))
    alt = f"📝 {title}｜{len(decisions)} 項決議、{len(numbered)} 項待辦：" + "；".join(
        f"{t.get('owner')}：{t.get('task')}" for _, t in numbered)
    return flex(alt, bubbles)


def todo_card(items: list[tuple[int, dict, dict]], done_count: int) -> FlexMessage:
    """尚未完成的待辦卡：每項有完成／修改按鈕。items = [(編號, 待辦, 所屬會議)]"""
    sub = f"已完成 {done_count} 項沒有列出" if done_count else "點按鈕直接完成或修改"
    rows = [task_row(no, t) for no, t, _m in items]
    bubbles = []
    for i in range(0, max(len(rows), 1), TASKS_PER_BUBBLE):
        chunk = rows[i:i + TASKS_PER_BUBBLE] or [text("全部都完成了 🎉", size="md")]
        bubbles.append(bubble(header(f"📋 尚未完成的待辦（{len(items)}）" if i == 0 else "📋 待辦（續）", sub), chunk))
    alt = f"📋 尚未完成的待辦 {len(items)} 項：" + "；".join(f"#{no} {t.get('owner')}：{t.get('task')}" for no, t, _ in items)
    return flex(alt, bubbles)
