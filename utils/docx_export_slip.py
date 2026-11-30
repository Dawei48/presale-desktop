"""
docx_export_slip.py — 预售表导出（按窑口，商务单据风格）

设计取向：这是给窑口师傅照着做活的单子，不是给评审看的排版作品。
· 有 logo、有格子、有斑马纹 —— 一眼看清哪行是哪行
· 表头用暖墨色，和朱砂印章呼应（老版本用深蓝 #0F172A，和红印章打架）
· 边框细而软，不用 Word 默认的黑框
· 保留「— 放心预 —」落款
"""
import io
import os
from datetime import datetime

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

FONT_CN = "等线"
FONT_EN = "Arial"

INK = RGBColor(0x2B, 0x27, 0x24)        # 暖墨（正文）
INK_2 = RGBColor(0x6B, 0x66, 0x60)      # 次级
INK_3 = RGBColor(0x9A, 0x95, 0x8E)      # 弱
HEAD_BG = "2B2724"                       # 表头底色：暖黑
ZEBRA = "F0EBE4"                         # 斑马纹：暖砂色，打印能看见
GRID = "D6D1CA"                          # 网格线


def _set_run(run, size=10.5, bold=False, color=INK, cn=FONT_CN):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = FONT_EN
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), cn)
    rfonts.set(qn("w:ascii"), FONT_EN)
    rfonts.set(qn("w:hAnsi"), FONT_EN)


def _shade(cell, fill):
    cell._tc.get_or_add_tcPr().append(
        parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:fill="{fill}"/>'))


def _table_borders(table, color=GRID, sz=4):
    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:" + edge)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tblPr.append(borders)


def _fixed_layout(table, widths):
    """把列宽真正钉死。

    只设 cell.width 不够：Word / WPS 默认是「按内容自动摊平」布局，
    表里一有长中文就把我们设的 cm 全摊成均分——产品名列被压成两三个字宽、
    「牡丹」被拆成「牡/丹」。必须写 w:tblLayout=fixed + tblW + 每列 gridCol。
    """
    tbl = table._tbl
    tblPr = tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)

    TWIPS = 635                       # 1 twip = 635 EMU；Length 是 int(EMU)
    tw = [int(w) // TWIPS for w in widths]
    tblW = tblPr.find(qn("w:tblW"))
    if tblW is None:
        tblW = OxmlElement("w:tblW")
        tblPr.append(tblW)
    tblW.set(qn("w:type"), "dxa")
    tblW.set(qn("w:w"), str(sum(tw)))

    grid = tbl.find(qn("w:tblGrid"))
    if grid is not None:
        for gc, w in zip(grid.findall(qn("w:gridCol")), tw):
            gc.set(qn("w:w"), str(w))


def _valign(cell, val="center"):
    tcPr = cell._tc.get_or_add_tcPr()
    va = tcPr.find(qn("w:vAlign"))
    if va is None:
        va = OxmlElement("w:vAlign")
        tcPr.append(va)
    va.set(qn("w:val"), val)


def _cell(cell, text, size=10.5, bold=False, color=INK,
          align=WD_ALIGN_PARAGRAPH.LEFT):
    p = cell.paragraphs[0]
    for r in list(p.runs):
        r._element.getparent().remove(r._element)
    p.alignment = align
    pf = p.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    run = p.add_run(str(text) if text is not None else "")
    _set_run(run, size=size, bold=bold, color=color)
    _valign(cell)


def _row_height(row, cm):
    trPr = row._tr.get_or_add_trPr()
    h = OxmlElement("w:trHeight")
    h.set(qn("w:val"), str(int(cm * 567)))
    h.set(qn("w:hRule"), "atLeast")
    trPr.append(h)


def _image_stream(path, max_px=520):
    try:
        from utils.image_utils import resolve_image_path
        path = resolve_image_path(path)
    except Exception:
        pass
    if not path:
        return None
    try:
        from PIL import Image
        if str(path).startswith("http"):
            import urllib.request
            with urllib.request.urlopen(path, timeout=8) as resp:
                img = Image.open(io.BytesIO(resp.read()))
        else:
            if not os.path.exists(path):
                return None
            img = Image.open(path)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        img.thumbnail((max_px, max_px), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85, optimize=True)
        buf.seek(0)
        return buf
    except Exception:
        return None


def _fmt_date(raw):
    """'2026-11-20 15:33:21' → '2026/11/20'（年份写全、不补零，跟老板的表一致）。"""
    s = (raw or "").strip()
    if not s:
        return ""
    for fmt, cut in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            d = datetime.strptime(s[:cut].replace("T", " "), fmt)
            return f"{d.year}/{d.month}/{d.day}"
        except ValueError:
            continue
    return s[:10]


def _sort_key(raw):
    """'2026-11-20 15:33:21' → (2026, 11, 20)，用来按日期排序（不受 '9/3' 这类写法影响）。"""
    s = (raw or "").strip()
    for fmt, cut in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            d = datetime.strptime(s[:cut].replace("T", " "), fmt)
            return (d.year, d.month, d.day)
        except ValueError:
            continue
    return None


def _fmt_money(v):
    """2880 / 89.5 —— 纯数字，不带货币符号、不加千分位（老板的表就这么写）。"""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    return f"{v:.0f}" if abs(v - round(v)) < 0.005 else f"{v:.2f}"


def collect_presale_items(orders):
    """把预售单合并成「一款一行」。

    · 合并键：名字能拆出四要素（窑口/工艺/画片/器型）就按四要素合并——
      固定链接和闪购简写是同款货，必须合成一行，否则窑口拿到重复行；
    · 拆不出来的（词表没覆盖的名字）按商品 id 合并，绝不丢单。
    · 同一款在不同日期被不同买家下单：数量累加，日期全部留下（带每单件数）。
    """
    from utils.goods_parser import parse_goods_name, merge_key, is_recognizable

    items = {}
    for o in orders:
        raw_name = (o.get("product_name") or o.get("goods_name")
                    or o.get("product") or "未命名商品").strip()
        parsed = parse_goods_name(raw_name)
        if is_recognizable(parsed):
            key = "k:" + merge_key(parsed)
        else:
            key = "i:%s" % (o.get("product_id") or raw_name)
        name = raw_name          # 表里写原始商品名，不做「窑口 · 工艺 · 画片 · 器型」美化

        qty = int(o.get("quantity") or 1)
        amount = 0.0
        try:
            amount = float(o.get("amount") or 0)
        except (TypeError, ValueError):
            pass
        try:
            unit = float(o.get("product_price") or 0)
        except (TypeError, ValueError):
            unit = 0.0
        if unit <= 0 and qty:
            unit = amount / qty if amount else 0.0

        img = (o.get("product_image_path") or o.get("image_path") or "")
        it = items.get(key)
        if it is None:
            it = items[key] = {
                "name": name, "qty": 0, "prices": [], "dates": [], "notes": [],
                "image": img,
                "first_id": int(o.get("id") or 0),
                "first_key": None,
            }
        elif img and not it["image"]:
            # 同款多单里，只要有一单带图就用它——不要把整行图片弄丢
            it["image"] = img
        it["qty"] += qty
        if unit > 0:
            it["prices"].append(unit)

        d = _fmt_date(o.get("created_at"))
        if d:
            it["dates"].append((d, qty))
            k = _sort_key(o.get("created_at"))
            if k and (it["first_key"] is None or k < it["first_key"]):
                it["first_key"] = k

        note = (o.get("notes") or "").strip()
        if note and note not in it["notes"]:
            it["notes"].append(note)

    out = []
    for it in items.values():
        # 价格：同款价一致就一个数，不一致写成区间
        ps = sorted(set(round(p, 2) for p in it["prices"]))
        if not ps:
            it["price"] = ""
        elif len(ps) == 1:
            it["price"] = _fmt_money(ps[0])
        else:
            it["price"] = f"{_fmt_money(ps[0])}～{_fmt_money(ps[-1])}"

        # 日期：去重升序；只有一天就一个日期，多天再跟上每单件数明细
        by_date = {}
        for d, q in it["dates"]:
            by_date[d] = by_date.get(d, 0) + q
        days = sorted(by_date)
        # 一天就写这一天；多天就写「最早日期 起」+ 次行逐单明细，别把两串日期挤在同一行
        it["days"] = (days[0] + " 起") if len(days) > 1 else (days[0] if days else "")
        it["date_lines"] = ([(d, by_date[d]) for d in days] if len(days) > 1 else [])
        it["first_day"] = days[0] if days else ""
        it["notes_s"] = "、".join(it["notes"])
        out.append(it)

    # 按预售日期先后排：早下的单排前面，窑口从上往下做。
    # 同一天再按录入顺序，保证两次导出顺序一致。
    out.sort(key=lambda x: (x["first_key"] or (99999999,), x["first_id"]))
    return out


def _new_doc():
    """新文档 + A4 竖版页面 + 正文字体，一次配好。"""
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.PORTRAIT
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin = Cm(1.5)
    sec.bottom_margin = Cm(1.5)
    sec.left_margin = Cm(1.8)
    sec.right_margin = Cm(1.8)

    style = doc.styles["Normal"]
    style.font.name = FONT_EN
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    return doc


def _append_presale_section(doc, kiln_name, orders, brand_name=None):
    """往已有文档里追加一张预售表（一个窑口一节）。返回 (款数, 件数)。"""
    items = collect_presale_items(orders)

    # ── 抬头：logo ──
    try:
        from config import _find_resource
        logo = _find_resource("assets/logo.png")
        if os.path.exists(logo):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(2)
            p.add_run().add_picture(logo, width=Cm(2.2))
    except Exception:
        pass

    # ── 标题 ──
    title = (f"{kiln_name}预售"
             if kiln_name and kiln_name not in ("预售表", "预售", "全部") else "预售表")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(3)
    _set_run(p.add_run(title), size=17, bold=True, color=INK)

    # ── 副信息 ──
    n_kind = len(items)
    n_qty = sum(i["qty"] for i in items)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(10)
    meta = f"{datetime.now():%Y年%m月%d日}　共 {n_kind} 款　{n_qty} 件"
    if brand_name and brand_name not in meta:
        meta = brand_name + "　" + meta
    _set_run(p.add_run(meta), size=9.5, color=INK_2)

    # ── 表格 ──
    # 17.4cm 可用宽度：产品名给足（「古官 · 青玉 · 缠枝双凤 · 中压手杯」不能断成两截），
    # 价格/数量内容短就压窄，多的给日期列放多单明细
    headers = [("产品图片", Cm(1.8)), ("产品名", Cm(6.0)), ("产品价格", Cm(1.7)),
               ("预售数量", Cm(1.7)), ("预售日期", Cm(3.0)), ("备注", Cm(3.2))]
    table = doc.add_table(rows=1 + n_kind, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _table_borders(table)

    for ci, (_, w) in enumerate(headers):
        for cell in table.columns[ci].cells:
            cell.width = w
    _fixed_layout(table, [w for _, w in headers])

    hdr = table.rows[0]
    _row_height(hdr, 0.95)
    for ci, (label, w) in enumerate(headers):
        c = hdr.cells[ci]
        c.width = w
        _cell(c, label, size=9, bold=True,
              color=RGBColor(0xFF, 0xFF, 0xFF), align=WD_ALIGN_PARAGRAPH.CENTER)
        _shade(c, HEAD_BG)

    for ri, it in enumerate(items):
        row = table.rows[ri + 1]
        _row_height(row, 2.3)
        for ci, (_, w) in enumerate(headers):
            row.cells[ci].width = w

        # 图片
        cell_img = row.cells[0]
        buf = _image_stream(it["image"])
        if buf:
            p_img = cell_img.paragraphs[0]
            for r in list(p_img.runs):
                r._element.getparent().remove(r._element)
            p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_img.paragraph_format.space_before = Pt(3)
            p_img.paragraph_format.space_after = Pt(3)
            p_img.add_run().add_picture(buf, width=Cm(1.9))
            _valign(cell_img)
        else:
            _cell(cell_img, "—", size=9, color=INK_3, align=WD_ALIGN_PARAGRAPH.CENTER)

        _cell(row.cells[1], it["name"], size=10, bold=True)
        _cell(row.cells[2], it["price"], size=10,
              color=RGBColor(0x9A, 0x95, 0x8E), align=WD_ALIGN_PARAGRAPH.CENTER)
        _cell(row.cells[3], it["qty"], size=11, bold=True,
              align=WD_ALIGN_PARAGRAPH.CENTER)

        # 日期：主行写全部日期；同款多单时第二行灰色小字给每单件数
        cell_d = row.cells[4]
        _cell(cell_d, it["days"], size=10.5,
              color=RGBColor(0x25, 0x29, 0x31), align=WD_ALIGN_PARAGRAPH.CENTER)
        # 同一款多单：每单一行「11-20 ×1」，一行一件事，不会被折行劈开
        for d, q in it["date_lines"]:
            p2 = cell_d.add_paragraph()
            p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p2.paragraph_format.space_before = Pt(0.5)
            p2.paragraph_format.space_after = Pt(0)
            _set_run(p2.add_run(f"{d} ×{q}"), size=9, color=INK_2)

        _cell(row.cells[5], it["notes_s"], size=10.5, color=INK)

        if ri % 2 == 0:
            for ci in range(len(headers)):
                _shade(row.cells[ci], ZEBRA)

    # ── 合计 ──
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(0)
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _set_run(p.add_run(f"合计　{n_kind} 款　{n_qty} 件"), size=10.5, bold=True)

    # ── 落款 ──
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run(p.add_run("— 放心预 —"), size=9.5, color=INK_2)

    return n_kind, n_qty


def export_presale_docx(kiln_name, orders, filepath, brand_name=None):
    """按窑口导出「预售表」：一窑一张，给窑口师傅照着做货。

    列：产品图片 / 产品名 / 产品价格 / 预售数量 / 预售日期 / 备注
    返回 (款数, 件数)。
    """
    doc = _new_doc()
    n_kind, n_qty = _append_presale_section(doc, kiln_name, orders, brand_name)
    doc.save(filepath)
    return n_kind, n_qty


def export_presale_multi_docx(groups, filepath):
    """多个窑口导进同一个 Word：每个窑口一节、节间分页。

    groups: [(窑口名, 订单列表), ...]（空窑口会被跳过）
    返回 (窑口数, 总款数, 总件数)。
    """
    doc = _new_doc()
    used = 0
    kinds = qty = 0
    for name, rows in groups:
        if not rows:
            continue
        if used:
            doc.add_page_break()            # 一窑一页，师傅撕页也好分
        k, q = _append_presale_section(doc, name, rows)
        kinds += k
        qty += q
        used += 1
    if not used:
        return 0, 0, 0
    doc.save(filepath)
    return used, kinds, qty
