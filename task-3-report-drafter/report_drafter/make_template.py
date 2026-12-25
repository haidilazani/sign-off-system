"""Build templates/report_template.docx. Run once, then restyle the file in Word if you like."""
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import SECTIONS
from .docx_reader import VALUES_HEADER
from .render import TEMPLATE

NAVY, GREY, LINE, PALE = RGBColor(0x1F, 0x3A, 0x5F), RGBColor(0x59, 0x59, 0x59), "BFC7D1", "EEF2F6"


def _child(parent, tag: str, **attributes):
    e = OxmlElement(tag)
    for k, v in attributes.items():
        e.set(qn(f"w:{k}"), str(v))
    parent.append(e)
    return e


# Word expects child elements in a fixed order, so new ones go before these
_AFTER_SHADE = ("w:tabs", "w:spacing", "w:ind", "w:contextualSpacing", "w:jc", "w:outlineLvl", "w:vAlign")


def _shade(properties, fill: str) -> None:
    shade = _child(properties, "w:shd", val="clear", color="auto", fill=fill)
    properties.insert_element_before(shade, *_AFTER_SHADE)


def _style(doc, name: str, *, size: float, bold=False, color=None, before=0, after=6, fill="", based_on="Normal"):
    exists = name in [s.name for s in doc.styles]
    s = doc.styles[name] if exists else doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    if name != "Normal":
        s.base_style = doc.styles[based_on]
    s.font.name, s.font.size, s.font.bold = "Calibri", Pt(size), bold
    fonts = s.element.get_or_add_rPr().get_or_add_rFonts()
    for a in list(fonts.attrib):  # theme fonts would win over Calibri
        if a.endswith("Theme"):
            del fonts.attrib[a]
    if color is not None:
        s.font.color.rgb = color
    s.paragraph_format.space_before, s.paragraph_format.space_after = Pt(before), Pt(after)
    if fill:
        _shade(s.element.get_or_add_pPr(), fill)
    return s


def _table(doc, rows, widths, header: bool, label_column: bool = False):
    t = doc.add_table(rows=len(rows), cols=len(widths))
    t.autofit = False
    borders = _child(t._tbl.tblPr, "w:tblBorders")
    t._tbl.tblPr.insert_element_before(borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook")
    for side in ("top", "bottom", "insideH"):
        _child(borders, f"w:{side}", val="single", sz=4, space=0, color=LINE)
    indent = _child(t._tbl.tblPr, "w:tblInd", w=108, type="dxa")  # line the cell text up with the body text's edge
    t._tbl.tblPr.insert_element_before(indent, "w:tblBorders")
    for c, width in enumerate(widths):
        t.columns[c].width = Cm(width)
    for r, row in enumerate(rows):
        _child(t.rows[r]._tr.get_or_add_trPr(), "w:cantSplit")
        for c, text in enumerate(row):
            cell = t.cell(r, c)
            cell.width = Cm(widths[c])
            strong = (header and r == 0) or (label_column and c == 0)
            cell.paragraphs[0].style = doc.styles["Table Label" if strong else "Table Text"]
            cell.paragraphs[0].add_run(text)
            if header and r == 0:
                _shade(cell._tc.get_or_add_tcPr(), PALE)
    if header:
        _child(t.rows[0]._tr.get_or_add_trPr(), "w:tblHeader")
    return t


def _field(paragraph, code: str) -> None:
    for kind in ("begin", None, "separate", "text", "end"):
        run = paragraph.add_run()
        if kind is None:
            _child(run._r, "w:instrText").text = code
        elif kind == "text":
            run.text = "1"
        else:
            _child(run._r, "w:fldChar", fldCharType=kind)


def build(path=TEMPLATE) -> None:
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2.5)
    page.top_margin, page.bottom_margin = Cm(2.5), Cm(1.8)

    _style(doc, "Normal", size=11, after=8).paragraph_format.line_spacing = 1.1
    title = _style(doc, "Title", size=24, bold=True, color=NAVY, after=2)
    for border in title.element.pPr.findall(qn("w:pBdr")):
        title.element.pPr.remove(border)
    _style(doc, "Subtitle", size=13, color=GREY, after=12).font.italic = False
    _style(doc, "Heading 1", size=15, bold=True, color=NAVY, before=12, after=4).paragraph_format.keep_with_next = True
    _style(doc, "Table Text", size=10.5, before=3, after=3)
    _style(doc, "Table Label", size=10.5, bold=True, color=NAVY, before=3, after=3)
    _style(doc, "Note", size=9.5, color=GREY, before=4, after=10)
    _style(doc, "Status Final", size=12, bold=True, color=RGBColor(0x1B, 0x5E, 0x3A), fill="E6F2EA", after=0)
    _style(doc, "Status Needs Review", size=12, bold=True, color=RGBColor(0x8A, 0x3B, 0x00), fill="FDEFE2", after=0)
    for name in ("Header", "Footer"):
        style = _style(doc, name, size=9, color=GREY, after=0)
        style.paragraph_format.tab_stops.clear_all()
        style.paragraph_format.tab_stops.add_tab_stop(Cm(16), WD_TAB_ALIGNMENT.RIGHT)

    footer = page.footer.paragraphs[0]
    page.header.paragraphs[0].add_run("{{project_name}}")
    page.header.add_paragraph(style="Header").add_run("Status: {{status}}")
    footer.add_run("Illustrative sample. Not for engineering use.\tPage ")
    _field(footer, "PAGE")
    footer.add_run(" of ")
    _field(footer, "NUMPAGES")

    doc.add_paragraph("{{project_name}}", style="Title")
    doc.add_paragraph("{{doc_type}}, {{report_date}}", style="Subtitle")
    doc.add_paragraph("Status: {{status}}", style="Status Needs Review")
    doc.add_paragraph("{{status_note}}", style="Note")
    _table(doc, [("Project", "{{project_name}}"), ("Document type", "{{doc_type}}"), ("Date", "{{report_date}}"),
                 ("Source file", "{{source_file}}"), ("Drafted by", "{{drafted_by}}"), ("Checked by", "{{checked_by}}")],
           (4, 12), header=False, label_column=True)
    doc.add_paragraph("Illustrative: every figure in this report is a sample and has not been verified by a "
                      "licensed engineer.", style="Note")

    for key, heading in SECTIONS.items():
        doc.add_paragraph(heading, style="Heading 1")
        doc.add_paragraph("{{" + key + "}}")
        if key == "key_results":
            t = _table(doc, [VALUES_HEADER, ("{{value_name}}", "{{value}}", "{{value_unit}}")], (8, 4, 4), header=True)
            for row in t.rows:
                row.cells[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    doc.add_paragraph(style="Note")
    approval = _table(doc, [("Approval", "To be completed by a person"), ("Name", ""), ("Decision", ""), ("Date", "")],
                      (4, 12), header=True)
    for row in approval.rows[:-1]:  # never split the sign-off table over two pages
        for cell in row.cells:
            cell.paragraphs[0].paragraph_format.keep_with_next = True
    doc.settings.element.find(qn("w:zoom")).set(qn("w:percent"), "100")  # python-docx leaves out a required attribute
    doc.core_properties.author = ""
    doc.core_properties.comments = ""
    doc.core_properties.title = "Report template"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))


if __name__ == "__main__":
    build()
    print(f"Wrote {TEMPLATE}")
