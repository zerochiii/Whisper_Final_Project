"""把 docs/ 的 Markdown 報告素材整理成一份 Word 草稿（NLP 期末專題新增）。

    cd Whisper_Final_Project
    python docs/make_word.py          # 產生 docs/期末專題報告素材_草稿.docx

docs/ 的文件更新後重新執行即可。架構圖的 Mermaid 已預先轉成 docs/images/*.png。
只支援這些文件用到的 Markdown：# 標題、段落、> 引言、- / 1. 清單、- [ ] 勾選清單、表格、``` 程式碼、
**粗體**、`程式碼`、[文字](連結)。
"""
import re
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT  # noqa: F401
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
OUT = DOCS / "期末專題報告素材_草稿.docx"
FONT, EAST, MONO = "Arial", "Microsoft JhengHei", "Menlo"
NAVY = RGBColor(0x1E, 0x3A, 0x5F)
GITHUB = "https://github.com/zerochiii/Whisper_Final_Project/tree/line-bot"

CHAPTERS = [   # (章節標題, 檔案, 要不要跳過檔案的第一個 # 標題)
    ("一、系統架構", DOCS / "架構圖.md"),
    ("二、功能說明", ROOT / "line_bot" / "README_LINE.md"),
    ("三、新舊差異（沿用與新增）", DOCS / "新舊差異.md"),
    ("四、部署流程", DOCS / "部署流程.md"),
    ("五、測試紀錄", DOCS / "測試紀錄.md"),
    ("六、遇到的問題與解法", DOCS / "遇到的問題.md"),
    ("七、Demo 腳本", DOCS / "demo腳本.md"),
]
MERMAID_IMAGES = ["架構圖_系統架構.png", "架構圖_語音處理時序.png", "架構圖_文字分流.png"]
SCREENSHOTS = [
    "會議紀錄卡（傳語音後推播的卡片，含進度條、待辦勾選鈕）",
    "待辦卡（依期限排序，有「剩 1 天」「過期」徽章）",
    "點待辦後的修改選單（負責人、期限日曆、內容、狀態、刪除）",
    "待辦追蹤卡（完成／未完成／沒提到）",
    "問答（例如「Demo 什麼時候要練習」的回答）",
    "群組：只 @Bot 叫出的教學選單卡",
    "群組：兩人先後紀錄併入同一場會議（顯示是誰補充）",
    "處理中小卡（收到語音、約幾秒後傳回）",
]


# ---------------------------------------------------------------- 樣式
def set_font(run_or_style, size=None, bold=None, color=None, mono=False):
    f = run_or_style.font
    f.name = MONO if mono else FONT
    rpr = run_or_style.element.get_or_add_rPr() if hasattr(run_or_style.element, "get_or_add_rPr") \
        else run_or_style.element.rPr
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), EAST)
    if size:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if color is not None:
        f.color.rgb = color


def setup(doc: Document):
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    sec.left_margin = sec.right_margin = Cm(2.2)
    sec.top_margin = sec.bottom_margin = Cm(2.2)
    st = doc.styles
    normal = st["Normal"]
    normal.font.name = FONT
    normal.element.get_or_add_rPr()
    set_font(normal, 11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.3
    for name, size in (("Title", 26), ("Heading 1", 18), ("Heading 2", 14), ("Heading 3", 12)):
        s = st[name]
        s.element.get_or_add_rPr()
        set_font(s, size, True, NAVY)
        s.paragraph_format.keep_with_next = True
        s.paragraph_format.space_before = Pt(18 if name == "Heading 1" else 12)
        s.paragraph_format.space_after = Pt(6)
    for name in ("List Bullet", "List Number", "List Bullet 2"):
        st[name].element.get_or_add_rPr()
        set_font(st[name], 11)
    # 開檔時提示更新目錄
    settings = doc.settings.element
    upd = OxmlElement("w:updateFields")
    upd.set(qn("w:val"), "true")
    settings.append(upd)


def shade(cell_or_par, hex_color: str):
    el = cell_or_par._tc.get_or_add_tcPr() if hasattr(cell_or_par, "_tc") else cell_or_par._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    el.append(shd)


# ---------------------------------------------------------------- 行內格式
INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")


def add_inline(par, text: str, size=None, bold_all=False):
    text = re.sub(r"<br\s*/?>", " ", text).replace("&lt;", "<").replace("&gt;", ">")
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            add_inline(par, part[2:-2], size, bold_all=True)       # 粗體裡可能還有 `程式碼`
        elif part.startswith("`") and part.endswith("`"):
            r = par.add_run(part[1:-1])
            set_font(r, (size or 11) - 1, bold_all, RGBColor(0xA3, 0x2D, 0x2D), mono=True)
        elif part.startswith("["):
            label, url = re.match(r"\[([^\]]+)\]\(([^)]+)\)", part).groups()
            r = par.add_run(label.strip("`") + (f"（{url}）" if url.startswith("http") else ""))
            set_font(r, size, bold_all, RGBColor(0x18, 0x5F, 0xA5))
        else:
            r = par.add_run(part)
            set_font(r, size, bold_all or None)


# ---------------------------------------------------------------- 區塊
def add_table(doc, rows: list[list[str]]):
    header, body = rows[0], [r for r in rows[1:] if not all(re.fullmatch(r":?-{2,}:?", c.strip()) for c in r)]
    n = len(header)
    t = doc.add_table(rows=1 + len(body), cols=n)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    # 欄寬依內容長度分配（每欄最少 2.2 cm），總寬 16.6 cm
    def vis_len(c):
        return sum(2 if ord(ch) > 0x2E80 else 1 for ch in re.sub(r"[`*]|\[|\]\([^)]*\)", "", c))
    need = [max(6, min(60, max(vis_len(r[j]) if j < len(r) else 0 for r in [header] + body))) for j in range(n)]
    total_cm, min_cm = 16.6, 2.2
    widths = [max(min_cm, total_cm * x / sum(need)) for x in need]
    widths = [w * total_cm / sum(widths) for w in widths]
    for i, row in enumerate([header] + body):
        for j in range(n):
            cell = t.cell(i, j)
            cell.width = Cm(widths[j])
            cell.paragraphs[0].paragraph_format.space_after = Pt(0)
            add_inline(cell.paragraphs[0], row[j].strip() if j < len(row) else "", 9.5, bold_all=(i == 0))
            if i == 0:
                shade(cell, "E6F1FB")
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def add_code(doc, lines: list[str]):
    for k, line in enumerate(lines or [""]):
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_after = Pt(0) if k < len(lines) - 1 else Pt(8)
        pf.space_before = Pt(0)
        pf.line_spacing = 1.0
        pf.left_indent = Cm(0.4)
        shade(p, "F1EFE8")
        r = p.add_run(line or " ")
        set_font(r, 9, mono=True)


def split_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [c.replace("\\|", "|") for c in cells]


def render_markdown(doc, text: str, images: list[str] | None = None):
    lines = text.splitlines()
    i, first_h1 = 0, True
    images = list(images or [])
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):                               # 程式碼 / Mermaid
            lang = s[3:].strip()
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            block = lines[i + 1:j]
            if lang == "mermaid" and images:
                pic = doc.add_picture(str(DOCS / "images" / images.pop(0)), width=Cm(15.5))
                if pic.height > Cm(22):                       # 太高的圖縮到一頁放得下（A4 版心約 25 cm）
                    pic.width = int(pic.width * Cm(22) / pic.height)
                    pic.height = Cm(22)
                doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                add_code(doc, block)
            i = j + 1
            continue
        if s.startswith("|"):                                 # 表格
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            add_table(doc, rows)
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:                                                 # 標題：檔案的 # 由章節標題取代
            level = len(m.group(1))
            if level == 1 and first_h1:
                first_h1 = False
            else:
                h = doc.add_heading(level=min(level, 3))
                add_inline(h, re.sub(r"^[一二三四五六七八九十]+、\s*", "", m.group(2)))   # 避免和章節的「一、」重複
                for r in h.runs:
                    set_font(r, None, True, NAVY)
            i += 1
            continue
        if s.startswith(">"):                                 # 引言
            if not re.sub(r"^>\s*", "", s):
                i += 1
                continue
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.5)
            shade(p, "F7F6F2")
            add_inline(p, re.sub(r"^>\s?(-\s)?", "", s), 10)
            i += 1
            continue
        m = re.match(r"^(\s*)(-|\d+\.)\s+(\[[ x]\]\s+)?(.*)", line)
        if m:                                                 # 清單
            indent, mark, box, body = m.groups()
            style = "List Number" if mark[0].isdigit() else ("List Bullet 2" if len(indent) >= 2 else "List Bullet")
            p = doc.add_paragraph(style=style)
            p.paragraph_format.space_after = Pt(2)
            add_inline(p, ("☐ " if box else "") + body)
            i += 1
            continue
        if s in ("---", "***"):
            i += 1
            continue
        if not s:
            i += 1
            continue
        buf = [s]                                             # 段落（連續的行合併）
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(\s*[-#>|]|\s*\d+\.\s|```)", lines[i]):
            buf.append(lines[i].strip())
            i += 1
        add_inline(doc.add_paragraph(), "".join(buf))


# ---------------------------------------------------------------- 文件
def cover(doc):
    for _ in range(5):
        doc.add_paragraph()
    t = doc.add_paragraph(style="Title")
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t.add_run("AI 會議助手 LINE Bot")
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("1151 自然語言處理實務　期末專題　報告素材（草稿）")
    set_font(r, 14, False, NAVY)
    for _ in range(3):
        doc.add_paragraph()
    for label, value in [("組員", "陳又台、陳芷琳、吳子琪"), ("程式碼", GITHUB + "（line-bot 分支）"),
                         ("整理日期", date.today().strftime("%Y-%m-%d"))]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r1 = p.add_run(f"{label}：")
        set_font(r1, 11, True)
        r2 = p.add_run(value)
        set_font(r2, 11)
    for _ in range(3):
        doc.add_paragraph()
    note = doc.add_paragraph()
    note.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = note.add_run("本文件由 GitHub docs/ 資料夾的 Markdown 素材自動整理（docs/make_word.py），"
                     "供撰寫正式報告參考，請依報告格式改寫；表格中的秒數、次數都是實際測試結果。")
    set_font(r, 9.5, False, RGBColor(0x5F, 0x5E, 0x5A))
    doc.add_page_break()


def toc(doc):
    h = doc.add_heading("目錄", level=1)
    for r in h.runs:
        set_font(r, None, True, NAVY)
    p = doc.add_paragraph()
    run = p.add_run()
    for tag, attr in (("w:fldChar", "begin"), ("w:instrText", None), ("w:fldChar", "separate")):
        el = OxmlElement(tag)
        if attr:
            el.set(qn("w:fldCharType"), attr)
        else:
            el.set(qn("xml:space"), "preserve")
            el.text = 'TOC \\o "1-2" \\h \\z \\u'
        run._r.append(el)
    t = OxmlElement("w:t")
    t.text = "（打開檔案時若詢問是否更新功能變數，請按「是」；或在這裡按右鍵 →「更新功能變數」產生目錄）"
    run._r.append(t)
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(end)
    doc.add_page_break()


def intro(doc):
    h = doc.add_heading("專題簡介", level=1)
    for r in h.runs:
        set_font(r, None, True, NAVY)
    for text in [
        "本專題把人工智慧導論期末專題的「AI 專題會議助手」（Streamlit 網頁：faster-whisper 語音轉逐字稿 → "
        "Gemini 整理結構化會議紀錄 → Chroma + LangChain 做 RAG 查詢）延伸成 LINE Bot，讓組員在手機的 LINE 一對一或群組裡，"
        "傳語音就能得到會議紀錄卡，並且可以直接在卡片上完成、修改待辦，或用自然語言查詢過去的會議。",
        "主要新增：LINE 介面（Flex 卡片、快捷按鈕、點選式修改、群組 @Bot）、先回覆再推播的長時間處理、"
        "每個群組／個人分開的知識庫（space_id）、待辦追蹤、同一場會議自動併入、人名辨識改善（成員名單＋拼音）、"
        "Gemini 額度用完時的備援。",
    ]:
        add_inline(doc.add_paragraph(), text)
    doc.add_page_break()


def appendix(doc):
    h = doc.add_heading("附錄：需要補上的截圖", level=1)
    for r in h.runs:
        set_font(r, None, True, NAVY)
    add_inline(doc.add_paragraph(), "建議用手機版 LINE 截圖（卡片與按鈕顯示最完整），貼在對應章節或這裡：")
    for s_ in SCREENSHOTS:
        p = doc.add_paragraph(style="List Bullet")
        add_inline(p, "☐ " + s_)


def main():
    doc = Document()
    setup(doc)
    cover(doc)
    toc(doc)
    intro(doc)
    for title, path in CHAPTERS:
        h = doc.add_heading(title, level=1)
        for r in h.runs:
            set_font(r, None, True, NAVY)
        render_markdown(doc, path.read_text(encoding="utf-8"),
                        MERMAID_IMAGES if path.name == "架構圖.md" else None)
        doc.add_page_break()
    appendix(doc)
    doc.save(OUT)
    print(f"📄 已產生 {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
