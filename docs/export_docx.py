#!/usr/bin/env python3
"""Xuất báo cáo docs/BaoCao_CaiTien_Croc.md sang định dạng Microsoft Word (.docx) chuẩn trình bày học thuật."""

import argparse
from pathlib import Path
import re
import sys

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Inches, Pt, RGBColor

NAVY = RGBColor(0x16, 0x3A, 0x6B)
ACCENT = RGBColor(0x1F, 0x6F, 0xD6)
INK = RGBColor(0x11, 0x18, 0x27)
MUTED = RGBColor(0x4B, 0x55, 0x63)
CODE_INK = RGBColor(0x0F, 0x17, 0x2A)

BODY_FONT = "Times New Roman"
CODE_FONT = "Consolas"

INLINE_TOKEN_RE = re.compile(
    r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|\*[^*]+\*|\$[^$]+\$)"
)
IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^(\s*)[*-]\s+(.+?)\s*$")


def _set_cell_shading(cell, hex_color):
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell, top=90, bottom=90, left=130, right=130):
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def _set_table_borders(table, border_color="CBD5E1"):
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="6" w:space="0" w:color="{border_color}"/>'
        f'<w:bottom w:val="single" w:sz="8" w:space="0" w:color="163A6B"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        '<w:left w:val="none"/><w:right w:val="none"/>'
        "</w:tblBorders>"
    )
    tbl_pr.append(borders)


def _add_bottom_border(paragraph, color="163A6B", sz="8"):
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = parse_xml(
        f'<w:pBdr {nsdecls("w")}>'
        f'<w:bottom w:val="single" w:sz="{sz}" w:space="4" w:color="{color}"/>'
        "</w:pBdr>"
    )
    p_pr.append(p_bdr)


def _add_callout_box(doc, lines):
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    cell.width = Cm(16.6)
    _set_cell_shading(cell, "F4F7FB")
    _set_cell_margins(cell, top=110, bottom=110, left=180, right=150)
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = parse_xml(
        f'<w:tcBorders {nsdecls("w")}>'
        '<w:left w:val="single" w:sz="18" w:space="0" w:color="1F6FD6"/>'
        '<w:top w:val="none"/><w:right w:val="none"/><w:bottom w:val="none"/>'
        "</w:tcBorders>"
    )
    tc_pr.append(borders)

    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.line_spacing = 1.2
    for idx, line in enumerate(lines):
        if idx > 0:
            p = cell.add_paragraph()
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.line_spacing = 1.2
        _append_inline(p, line, base_size=11, base_color=INK)

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(4)


def _style_run(run, *, font=BODY_FONT, size=11.5, bold=False, italic=False, color=INK):
    run.font.name = font
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic
    run.font.color.rgb = color
    r_pr = run._r.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        r_fonts.set(qn(attr), font)


def _append_inline(paragraph, text, *, base_size=11.5, base_color=INK, base_bold=False, base_italic=False):
    pos = 0
    for match in INLINE_TOKEN_RE.finditer(text):
        if match.start() > pos:
            r = paragraph.add_run(text[pos : match.start()])
            _style_run(r, size=base_size, bold=base_bold, italic=base_italic, color=base_color)
        token = match.group(0)
        if token.startswith("**") and token.endswith("**"):
            inner = token[2:-2]
            _append_inline(paragraph, inner, base_size=base_size, base_color=base_color, base_bold=True, base_italic=base_italic)
        elif token.startswith("`") and token.endswith("`"):
            r = paragraph.add_run(token[1:-1])
            _style_run(r, font=CODE_FONT, size=max(9.5, base_size - 1.5), bold=base_bold, color=CODE_INK)
        elif token.startswith("["):
            lbl_end = token.index("](")
            label = token[1:lbl_end]
            r = paragraph.add_run(label)
            _style_run(r, size=base_size, bold=base_bold, italic=base_italic, color=ACCENT)
        elif token.startswith("$") and token.endswith("$"):
            inner = token[1:-1].strip()
            r = paragraph.add_run(inner)
            _style_run(r, size=base_size, bold=base_bold, italic=True, color=base_color)
        elif token.startswith("*") and token.endswith("*"):
            inner = token[1:-1]
            _append_inline(paragraph, inner, base_size=base_size, base_color=base_color, base_bold=base_bold, base_italic=True)
        pos = match.end()

    if pos < len(text):
        r = paragraph.add_run(text[pos:])
        _style_run(r, size=base_size, bold=base_bold, italic=base_italic, color=base_color)


def _add_page_number_footer(section):
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r1 = p.add_run("Croc_Team-2 · Báo cáo Cải tiến Giao thức & Hiệu suất cho croc   |   Trang ")
    _style_run(r1, size=9.5, color=MUTED)
    fld = parse_xml(r'<w:fldSimple %s w:instr="PAGE"/>' % nsdecls("w"))
    p._p.append(fld)


def _configure_doc():
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.0)
    sec.bottom_margin = Cm(2.0)
    sec.left_margin = Cm(2.2)
    sec.right_margin = Cm(2.0)
    _add_page_number_footer(sec)

    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(11.5)
    normal.font.color.rgb = INK
    return doc


def _add_table(doc, table_lines):
    rows_raw = []
    for line in table_lines:
        stripped = line.strip().strip("|")
        cells = [c.strip() for c in stripped.split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
            continue
        rows_raw.append(cells)
    if not rows_raw:
        return

    ncols = len(rows_raw[0])
    tbl = doc.add_table(rows=len(rows_raw), cols=ncols)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(tbl)

    for r_idx, row_cells in enumerate(rows_raw):
        is_header = r_idx == 0
        row = tbl.rows[r_idx]
        if is_header:
            tr_pr = row._tr.get_or_add_trPr()
            tr_pr.append(OxmlElement("w:tblHeader"))
        for c_idx in range(ncols):
            cell = row.cells[c_idx]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _set_cell_margins(cell, top=75, bottom=75, left=100, right=100)
            if is_header:
                _set_cell_shading(cell, "163A6B")
            elif r_idx % 2 == 0:
                _set_cell_shading(cell, "F8FAFC")
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.12
            txt = row_cells[c_idx] if c_idx < len(row_cells) else ""
            _append_inline(
                p,
                txt,
                base_size=10.0,
                base_color=RGBColor(0xFF, 0xFF, 0xFF) if is_header else INK,
                base_bold=is_header,
            )

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def convert_markdown_to_docx(md_path: Path, out_path: Path):
    lines = md_path.read_text(encoding="utf-8").splitlines()
    doc = _configure_doc()
    base_dir = md_path.parent
    fig_counter = 0

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped == "---":
            i += 1
            continue

        # Blockquote -> callout box
        if stripped.startswith(">"):
            q_lines = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            _add_callout_box(doc, q_lines)
            continue

        # Markdown table
        if stripped.startswith("|") and "|" in stripped[1:]:
            t_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                t_lines.append(lines[i])
                i += 1
            _add_table(doc, t_lines)
            continue

        # Image
        img_match = IMAGE_RE.match(stripped)
        if img_match:
            alt, rel = img_match.groups()
            img_file = (base_dir / rel).resolve()
            if img_file.is_file():
                fig_counter += 1
                p_img = doc.add_paragraph()
                p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_img.paragraph_format.space_before = Pt(6)
                p_img.paragraph_format.space_after = Pt(3)
                p_img.paragraph_format.keep_with_next = True
                p_img.add_run().add_picture(str(img_file), width=Inches(6.35))

                p_cap = doc.add_paragraph()
                p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_cap.paragraph_format.space_before = Pt(0)
                p_cap.paragraph_format.space_after = Pt(8)
                _append_inline(p_cap, f"Hình {fig_counter}: {alt}", base_size=10.0, base_color=MUTED, base_italic=True)
            i += 1
            continue

        # Headings
        h_match = HEADING_RE.match(line)
        if h_match:
            level = len(h_match.group(1))
            text = h_match.group(2)
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            if level == 1:
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                p.paragraph_format.space_before = Pt(4)
                p.paragraph_format.space_after = Pt(8)
                _append_inline(p, text, base_size=17.5, base_color=NAVY, base_bold=True)
                _add_bottom_border(p, color="163A6B", sz="12")
            elif level == 2:
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(5)
                _append_inline(p, text, base_size=14.0, base_color=NAVY, base_bold=True)
                _add_bottom_border(p, color="CBD5E1", sz="6")
            elif level == 3:
                p.paragraph_format.space_before = Pt(10)
                p.paragraph_format.space_after = Pt(4)
                _append_inline(p, text, base_size=12.0, base_color=NAVY, base_bold=True)
            else:
                p.paragraph_format.space_before = Pt(7)
                p.paragraph_format.space_after = Pt(3)
                _append_inline(p, text, base_size=11.5, base_color=ACCENT, base_bold=True)
            i += 1
            continue

        # Bullets
        b_match = BULLET_RE.match(line)
        if b_match:
            indent_spaces = len(b_match.group(1))
            content = b_match.group(2)
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(1.5)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.line_spacing = 1.18
            if indent_spaces >= 2:
                p.paragraph_format.left_indent = Cm(1.2)
                p.paragraph_format.first_line_indent = Cm(-0.4)
                bullet_char = "◦  "
            else:
                p.paragraph_format.left_indent = Cm(0.65)
                p.paragraph_format.first_line_indent = Cm(-0.4)
                bullet_char = "•  "
            r_b = p.add_run(bullet_char)
            _style_run(r_b, size=11.5, bold=True, color=ACCENT)
            _append_inline(p, content, base_size=11.5, base_color=INK)
            i += 1
            continue

        # Normal paragraph
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(5)
        p.paragraph_format.line_spacing = 1.2
        _append_inline(p, stripped, base_size=11.5, base_color=INK)
        i += 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path, fig_counter


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("docs/BaoCao_CaiTien_Croc.md"))
    parser.add_argument("--output", type=Path, default=Path("docs/BaoCao_CaiTien_Croc.docx"))
    args = parser.parse_args(argv)
    out_path, figs = convert_markdown_to_docx(args.input, args.output)
    print(f"Generated {out_path} ({figs} figures)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
