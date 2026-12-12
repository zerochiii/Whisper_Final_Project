"""LINE Flex 卡片（NLP 期末專題新增）：會議紀錄卡、待辦卡、待辦追蹤卡、處理中小卡、教學卡。

設計（V1–V6）：
  - 配色：深藍＝會議、綠＝待辦、紫＝追蹤、琥珀＝決議；狀態與期限用彩色徽章
  - 每項待辦一列：負責人頭像（名字首字）＋內容＋期限倒數／狀態徽章＋右側勾選鈕；點整列開修改選單
  - 標題列有待辦完成進度條
按鈕一律用 postback：按下去在背景送資料給 Bot，聊天室不會多出「完成 2」這種指令文字。
每項待辦用固定的 id（不是 #編號）指定，舊卡片上的按鈕在刪除其他待辦後也不會指錯。
"""
import re
from datetime import date, datetime
from urllib.parse import urlencode

from linebot.v3.messaging import FlexContainer, FlexMessage, PostbackAction, MessageAction

# ---------------------------------------------------------------- 配色
NAVY, NAVY_SUB, NAVY_TRACK = "#1E3A5F", "#C9D6E8", "#2E4E78"          # 會議
TEAL, TEAL_SUB, TEAL_TRACK = "#0F6E56", "#E1F5EE", "#2E8A70"          # 待辦
PURPLE, PURPLE_SUB = "#3C3489", "#CECBF6"                              # 追蹤
GREEN, MINT = "#1D9E75", "#5DCAA5"
GRAY, LIGHT, INK = "#888780", "#F1EFE8", "#2C2C2A"
GREEN_LINE = "#06C755"                                                  # LINE 綠（教學卡主按鈕）
CHIP = {   # (底色, 字色)
    "red": ("#FCEBEB", "#791F1F"), "amber": ("#FAEEDA", "#633806"), "blue": ("#E6F1FB", "#0C447C"),
    "green": ("#E1F5EE", "#085041"), "gray": ("#F1EFE8", "#5F5E5A"), "purple": ("#EEEDFE", "#3C3489"),
}
AVATAR = [("#EEEDFE", "#3C3489"), ("#FBEAF0", "#72243E"), ("#E1F5EE", "#085041"),
          ("#FAECE7", "#712B13"), ("#E6F1FB", "#0C447C"), ("#FAEEDA", "#633806")]
STATUS_COLOR = {"未開始": "gray", "進行中": "blue", "待確認": "amber", "已完成": "green"}
WEEK = "一二三四五六日"
TASKS_PER_BUBBLE = 6


# ---------------------------------------------------------------- 基本元件
def pb(label: str, input_option: str | None = None, fill_in_text: str | None = None, **data) -> dict:
    """postback 動作。input_option：openVoice 直接打開錄音、openKeyboard 打開鍵盤（可預填 fill_in_text）。"""
    return PostbackAction(label=label, data=urlencode(data), input_option=input_option,
                          fill_in_text=fill_in_text).to_dict()


def msg(label: str, text_: str) -> dict:
    return MessageAction(label=label, text=text_).to_dict()


def text(t: str, **kw) -> dict:
    return {"type": "text", "text": t or " ", "wrap": True, **kw}


def box(contents: list, layout: str = "vertical", **kw) -> dict:
    return {"type": "box", "layout": layout, "contents": contents, **kw}


def chip(label: str, color: str) -> dict:
    """彩色小徽章。"""
    bg, fg = CHIP[color]
    return box([text(label, size="xxs", color=fg, wrap=False)], backgroundColor=bg, cornerRadius="10px",
               paddingStart="7px", paddingEnd="7px", paddingTop="1px", paddingBottom="1px", flex=0)


def avatar(name: str) -> dict:
    """負責人頭像：名字的第一個字（陳芷琳 → 芷），顏色依名字固定。"""
    name = name or "？"
    given = name[1:] if len(name) == 3 else name
    bg, fg = AVATAR[sum(map(ord, name)) % len(AVATAR)]
    return box([text(given[:1], size="sm", weight="bold", color=fg, align="center", gravity="center", wrap=False)],
               width="30px", height="30px", cornerRadius="15px", backgroundColor=bg, justifyContent="center",
               flex=0)


def progress(done: int, total: int, track: str, fill: str = MINT) -> dict:
    """進度條（Flex 用寬度百分比畫）。"""
    pct = 0 if not total else round(done * 100 / total)
    inner = [box([text(" ", size="xxs")], width=f"{max(pct, 1)}%", height="5px",
                 backgroundColor=fill if pct else track, cornerRadius="3px")]
    return box(inner, height="5px", backgroundColor=track, cornerRadius="3px", margin="md")


def parse_day(s: str | None) -> date | None:
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", (s or "").strip())
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def due_chip(deadline: str | None, done: bool) -> dict:
    """期限倒數：已過期／今天／剩 1–2 天用紅、剩 3–7 天琥珀、更久顯示日期；沒填期限灰色。"""
    d = parse_day(deadline)
    if done:
        return chip(f"{d.month}/{d.day}" if d else (deadline or "未定期限"), "gray")
    if not deadline:
        return chip("未定期限", "gray")
    if not d:
        return chip(deadline, "gray")                          # 「星期五」這種沒有換成日期的
    left = (d - date.today()).days
    if left < 0:
        return chip(f"過期 {-left} 天", "red")
    if left == 0:
        return chip("今天到期", "red")
    if left <= 2:
        return chip(f"剩 {left} 天", "red")
    if left <= 7:
        return chip(f"剩 {left} 天", "amber")
    return chip(f"{d.month}/{d.day}", "gray")


def check_button(t: dict) -> dict:
    """右側勾選鈕：未完成是綠框圓圈（按了就完成），已完成是實心綠勾。"""
    done = t.get("status") == "已完成"
    b = box([text("✓", size="sm", weight="bold", color="#FFFFFF" if done else GREEN, align="center",
                  gravity="center", wrap=False)],
            width="30px", height="30px", cornerRadius="15px", borderWidth="2px", borderColor=GREEN,
            backgroundColor=GREEN if done else "#FFFFFF", justifyContent="center", flex=0)
    if not done and t.get("id"):
        b["action"] = pb("完成", act="done", tid=t["id"])
    return b


def task_row(no, t: dict) -> dict:
    """一項待辦：頭像｜內容＋期限／狀態徽章｜勾選鈕。點整列（勾選鈕以外）開修改選單。"""
    done = t.get("status") == "已完成"
    status = t.get("status") or "待確認"
    chips = [due_chip(t.get("deadline"), done)]
    if not done:
        chips.append(chip(status, STATUS_COLOR.get(status, "gray")))
    middle = box([text(f"{t.get('task', '')}", size="sm", color=GRAY if done else INK,
                       decoration="line-through" if done else "none"),
                  text(f"#{no} {t.get('owner') or '未指定'}", size="xxs", color=GRAY),
                  box(chips, "horizontal", spacing="xs", margin="xs")],
                 flex=1, spacing="xs")
    row = box([avatar(t.get("owner")), middle, check_button(t)], "horizontal", spacing="md",
              paddingTop="10px", paddingBottom="10px", alignItems="center")
    if not done and t.get("id"):
        row["action"] = pb("修改", act="edit", tid=t["id"])
    return row


def divider() -> dict:
    return {"type": "separator", "color": "#E5E3DB"}


def rows_with_dividers(rows: list[dict]) -> list[dict]:
    out = []
    for i, r in enumerate(rows):
        if i:
            out.append(divider())
        out.append(r)
    return out


def head(title: str, sub: str, bg: str, sub_color: str, badge: dict | None = None,
         bar: dict | None = None, bar_label: str = "") -> dict:
    top = [text(title, weight="bold", size="lg", color="#FFFFFF", flex=1)]
    if badge:
        top.append(badge)
    items = [box(top, "horizontal", alignItems="center", spacing="sm"),
             text(sub, size="xs", color=sub_color, margin="sm")]
    if bar:
        items.append(bar)
        if bar_label:
            items.append(text(bar_label, size="xxs", color=sub_color, margin="xs"))
    return box(items, backgroundColor=bg, paddingAll="16px")


def link_row(links: list[tuple[str, dict]]) -> dict:
    """卡片底部的文字連結（用 box 做，不會像按鈕一樣被截斷）。"""
    cells = [box([text(label, size="sm", color="#185FA5", align="center", wrap=False)], action=act, flex=1,
                  paddingTop="10px", paddingBottom="10px") for label, act in links]
    return box(cells, "horizontal")


def bubble(header_: dict, body: list, footer: dict | None = None, size: str = "mega") -> dict:
    b = {"type": "bubble", "size": size, "header": header_,
         "body": box(body, spacing="sm", paddingAll="14px")}
    if footer:
        b["footer"] = box([divider(), footer], paddingAll="0px")
    return b


def flex(alt: str, bubbles: list[dict]) -> FlexMessage:
    contents = bubbles[0] if len(bubbles) == 1 else {"type": "carousel", "contents": bubbles[:12]}
    return FlexMessage(alt_text=alt[:400], contents=FlexContainer.from_dict(contents))


def nice_date(s: str | None) -> str:
    d = parse_day(s)
    return f"{d.month}/{d.day}（{WEEK[d.weekday()]}）" if d else (s or "日期未指定")


# ---------------------------------------------------------------- V1 會議紀錄卡
def record_card(m: dict, numbered: list[tuple[int, dict]], has_prev: bool) -> FlexMessage:
    title = m.get("meeting_title") or "會議紀錄"
    who = "、".join(m.get("contributors") or ([m["recorded_by"]] if m.get("recorded_by") else []))
    sub = f"📅 {nice_date(m.get('meeting_date'))}" + (f"　✍️ {who}" if who else "")
    tasks = [t for _, t in numbered]
    done = sum(1 for t in tasks if t.get("status") == "已完成")
    badge = chip("語音" if m.get("source") == "audio" else "文字", "green" if m.get("source") == "audio" else "purple")
    header_ = head(f"📝 {title}", sub, NAVY, NAVY_SUB, badge,
                   progress(done, len(tasks), NAVY_TRACK) if tasks else None,
                   f"待辦完成 {done} / {len(tasks)}" if tasks else "")

    body = [box([text(m.get("one_sentence_summary", ""), size="sm", color="#5F5E5A")],
                backgroundColor=LIGHT, cornerRadius="8px", paddingAll="10px")]
    decisions = [d.get("decision", "") if isinstance(d, dict) else str(d) for d in m.get("decisions", [])]
    for d in decisions:
        body.append(box([chip("決議", "amber"), text(d, size="sm", color=INK, flex=1)], "horizontal",
                        spacing="sm", margin="md", alignItems="flex-start"))
    first, rest = numbered[:TASKS_PER_BUBBLE], numbered[TASKS_PER_BUBBLE:]
    body.append(text(f"待辦（{len(numbered)}）　點一項可以修改", size="xs", color=GRAY, margin="lg"))
    body += rows_with_dividers([task_row(no, t) for no, t in first]) or [text("（沒有明確待辦）", size="sm", color=GRAY)]

    links = [("逐字稿", msg("逐字稿", "逐字稿")), ("文字版", pb("文字版", act="plain", mid=m.get("_id", "")))]
    if has_prev:
        links.append(("上次追蹤", msg("上次追蹤", "待辦追蹤")))
    bubbles = [bubble(header_, body, link_row(links))]
    for i in range(0, len(rest), TASKS_PER_BUBBLE):
        chunk = rest[i:i + TASKS_PER_BUBBLE]
        bubbles.append(bubble(head("待辦（續）", title, NAVY, NAVY_SUB),
                              rows_with_dividers([task_row(no, t) for no, t in chunk])))
    alt = f"📝 {title}｜{len(decisions)} 項決議、{len(numbered)} 項待辦：" + "；".join(
        f"{t.get('owner')}：{t.get('task')}" for _, t in numbered)
    return flex(alt, bubbles)


# ---------------------------------------------------------------- V2 待辦卡
def sort_key(item):
    """依期限排序：有日期的由近到遠 → 寫了但不是日期的 → 沒填期限的。"""
    _no, t, _m = item
    d = parse_day(t.get("deadline"))
    return (0, d.toordinal()) if d else ((1, 0) if t.get("deadline") else (2, 0))


def todo_card(items: list[tuple[int, dict, dict]], done_count: int) -> FlexMessage:
    items = sorted(items, key=sort_key)
    total = len(items) + done_count
    sub = "依期限排序，快到期的在上面"
    bubbles = []
    for i in range(0, max(len(items), 1), TASKS_PER_BUBBLE):
        chunk = items[i:i + TASKS_PER_BUBBLE]
        rows = rows_with_dividers([task_row(no, t) for no, t, _m in chunk]) or [text("全部都完成了 🎉", size="md")]
        if i == 0:
            header_ = head(f"📋 待辦 {len(items)} 項", sub, TEAL, TEAL_SUB, None,
                           progress(done_count, total, TEAL_TRACK), f"整體完成 {done_count} / {total}")
        else:
            header_ = head("📋 待辦（續）", sub, TEAL, TEAL_SUB)
        bubbles.append(bubble(header_, rows + [text("點勾勾完成；點一項可以改負責人、期限", size="xxs", color=GRAY,
                                                    margin="md")]))
    alt = f"📋 尚未完成的待辦 {len(items)} 項：" + "；".join(f"#{no} {t.get('owner')}：{t.get('task')}" for no, t, _ in items)
    return flex(alt, bubbles)


# ---------------------------------------------------------------- V3 待辦追蹤卡
def follow_card(prev: dict, cur: dict, groups: dict[str, list[tuple[dict, str]]], new: list[dict]) -> FlexMessage:
    """groups = {"已完成": [(待辦, 依據)], "未完成": […], "無法判斷": […]}"""
    n_done, n_todo, n_unk = (len(groups[k]) for k in ("已完成", "未完成", "無法判斷"))
    total = max(n_done + n_todo + n_unk, 1)
    seg = [box([text(" ", size="xxs")], flex=n, height="6px", backgroundColor=c, cornerRadius="3px")
           for n, c in ((n_done, GREEN), (n_todo, "#EF9F27"), (n_unk, "#B4B2A9")) if n]
    sub = f"{nice_date(prev.get('meeting_date'))} → {nice_date(cur.get('meeting_date'))}"
    header_ = head("🔁 上次待辦追蹤", sub, PURPLE, PURPLE_SUB)
    body = [box(seg, "horizontal", spacing="xs"),
            box([chip(f"完成 {n_done}", "green"), chip(f"未完成 {n_todo}", "amber"), chip(f"沒提到 {n_unk}", "gray")],
                "horizontal", spacing="xs", margin="sm"),
            text(f"上次：{prev.get('meeting_title', '')}", size="xxs", color=GRAY, margin="md")]
    label = {"已完成": ("完成", "green"), "未完成": ("未完成", "amber"), "無法判斷": ("沒提到", "gray")}
    rows = []
    for k in ("未完成", "無法判斷", "已完成"):                 # 需要注意的排前面
        for t, ev in groups[k]:
            rows.append(box([avatar(t.get("owner")),
                             box([text(t.get("task", ""), size="sm", color=INK),
                                  text(ev, size="xxs", color=GRAY, maxLines=2)], flex=1, spacing="xs"),
                             chip(*label[k])], "horizontal", spacing="md", alignItems="center",
                            paddingTop="8px", paddingBottom="8px"))
    body += rows_with_dividers(rows)
    if new:
        body.append(text(f"🆕 這次新增 {len(new)} 項", size="xs", color=PURPLE, weight="bold", margin="lg"))
        body += [text(f"・{t.get('owner')}：{t.get('task')}", size="sm", color=INK) for t in new]
    alt = (f"🔁 上次待辦追蹤：完成 {n_done}、未完成 {n_todo}、沒提到 {n_unk}"
           + (f"、新增 {len(new)}" if new else ""))
    return flex(alt, [bubble(header_, body)])


# ---------------------------------------------------------------- V5 處理中小卡
def processing_card(name: str, seconds_label: str, wait_label: str, ahead: int) -> FlexMessage:
    steps = box([chip("① 轉錄", "blue"), text("→", size="xxs", color=GRAY, flex=0), chip("② 整理", "gray"),
                 text("→", size="xxs", color=GRAY, flex=0), chip("③ 傳回卡片", "gray")],
                "horizontal", spacing="xs", alignItems="center", margin="md")
    body = [box([text("🎙️", size="xl", flex=0),
                 box([text(f"收到{name}（{seconds_label}）", size="sm", weight="bold", color=INK),
                      text(f"正在整理，{wait_label}後傳給你", size="xs", color=GRAY)], flex=1)],
                "horizontal", spacing="md", alignItems="center"), steps]
    if ahead:
        body.append(text(f"前面還有 {ahead} 個檔案在排隊", size="xs", color="#854F0B", margin="md"))
    b = {"type": "bubble", "size": "kilo", "body": box(body, paddingAll="14px")}
    alt = f"🎙️ 收到{name}（{seconds_label}），正在整理，{wait_label}後傳給你。" + (f"前面還有 {ahead} 個在排隊。" if ahead else "")
    return flex(alt, [b])


# ---------------------------------------------------------------- 教學卡（G3）
def help_card(is_group: bool) -> FlexMessage:
    """使用教學卡片。🎙️ 直接打開錄音、📝 打開鍵盤並預填「紀錄：」，其他按鈕直接執行。"""
    def btn(action: dict, primary=False) -> dict:
        b = {"type": "button", "height": "sm", "style": "primary" if primary else "secondary", "action": action}
        if primary:
            b["color"] = GREEN_LINE
        return b

    def row(*buttons) -> dict:
        return box(list(buttons), "horizontal", spacing="sm", margin="sm")

    steps = [text("① 開會時傳語音，或打「紀錄：…」", size="sm"),
             text("② 我整理成會議紀錄卡，待辦點勾勾就完成", size="sm"),
             text("③ 之後隨時問我過去的會議", size="sm")]
    body = steps + [{"type": "separator", "margin": "lg"},
                    row(btn(pb("🎙️ 錄音", act="hint_voice", input_option="openVoice"), True),
                        btn(pb("📝 打字紀錄", act="hint_record", input_option="openKeyboard", fill_in_text="紀錄："), True)),
                    row(btn(msg("📋 待辦", "待辦")), btn(msg("❓ 問問題", "查詢過去會議"))),
                    row(btn(msg("📝 最新會議", "最新會議")), btn(msg("🗂️ 會議列表", "會議列表")))]
    if is_group:
        body.append(text("👥 群組裡問問題請 @我，或用「？」結尾；只 @我 就會叫出這張選單。大家聊天時我不會插話。",
                         size="xxs", color=GRAY, margin="lg"))
    alt = "🤖 AI 會議助手：傳語音或「紀錄：…」整理會議；待辦、最新會議、問問題都可以直接問我"
    return flex(alt, [bubble(head("🤖 AI 會議助手", "三步驟整理會議紀錄", NAVY, NAVY_SUB), body)])
