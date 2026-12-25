"""Write the made-up sample PDFs and samples/expected.json.   python -m file_extraction.make_samples

Every project, place and figure is invented. The files are identical on every run.
"""
import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (BaseDocTemplate, Frame, ListFlowable, PageTemplate, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

from kcommon.settings import TASK_ROOT

NOTE = "Illustrative sample. Made-up data, not for engineering use."
W, H = A4
S = getSampleStyleSheet()
# Body text embeds a font that comes with reportlab: some viewers drop the ² and ³ of the built-in Helvetica.
for font in ("Vera", "VeraBd", "VeraIt", "VeraBI"):
    pdfmetrics.registerFont(TTFont(font, f"{font}.ttf"))
pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="VeraBd", italic="VeraIt", boldItalic="VeraBI")
BODY = S["BodyText"]
BODY.fontName, BODY.fontSize, BODY.leading = "Vera", 9, 14


def _p(text, style=BODY):
    return Paragraph(text, style)


def _grid(rows, widths, header=True):
    t = Table(rows, colWidths=widths, hAlign="LEFT")
    style = [("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 10)]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f3a5f")),
                  ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    t.setStyle(TableStyle(style))
    return t


def _simple(path, story):
    SimpleDocTemplate(str(path), pagesize=A4, invariant=1, title=path.stem, topMargin=22 * mm).build(story)


def _investigation(path, project, date, ref, results, remark):
    """Layout 1: two ruled tables."""
    _simple(path, [
        _p("SITE INVESTIGATION REPORT", S["Title"]), _p(f"<i>{NOTE}</i>"), Spacer(1, 10),
        _grid([["Project", project], ["Report date", date], ["Reference", ref]], [40 * mm, 110 * mm], header=False),
        Spacer(1, 16), _p("Summary of results", S["Heading2"]),
        _grid([["Parameter", "Value", "Unit"], *results], [80 * mm, 35 * mm, 35 * mm]),
        Spacer(1, 14), _p(remark)])


def site_investigation(path):
    _investigation(path, "Taman Seri Contoh Block A", "12 March 2026", "SI-014", [
        ["Allowable bearing capacity", "150", "kPa"], ["Depth to groundwater", "2.4", "m"],
        ["Number of boreholes", "3", "no."], ["Deepest borehole", "15.0", "m"]],
        "Boreholes BH1 to BH3 were sunk by rotary drilling. Soils are firm sandy clay over dense sand.")


def missing_field(path):
    _investigation(path, "Kampung Misal Community Hall", "2 April 2026", "SI-021", [
        ["Allowable bearing capacity", "110", "kPa"], ["Depth to groundwater", "not recorded", "-"],
        ["Number of boreholes", "4", "no."], ["Deepest borehole", "12.5", "m"]],
        "The standpipe was damaged before the water reading, so no groundwater value is reported.")


def equipment_report(path):
    """Layout 2: plain paragraphs, no table."""
    _simple(path, [
        _p("Equipment Report: Transfer Pump P-201", S["Heading1"]), _p(NOTE),
        _p("This report covers the performance test carried out for the Sungai Rekaan Pump Station project. "
           "It was issued on 2026-03-18 after a single day of running trials."), Spacer(1, 6),
        _p("The pump was started against a closed valve and brought up to its duty point over ten minutes. At the "
           "duty point the measured flow was 12.5 L/s at a discharge pressure of 3.2 bar. The motor drew 5.5 kW "
           "while turning at 1,450 rpm, which is within the nameplate rating of 7.5 kVA."), Spacer(1, 6),
        _p("No unusual noise was heard. The mechanical seal showed slight weeping during the first five minutes and "
           "then stayed dry. A repeat check is suggested after the first month of service.")])


def concrete_test(path):
    """Layout 3: two newspaper columns."""
    gap, top = 8 * mm, 45 * mm
    width = (W - 40 * mm - gap) / 2
    frames = [Frame(20 * mm + i * (width + gap), 150 * mm, width, H - 150 * mm - top, showBoundary=0) for i in (0, 1)]

    def heading(c, _):
        c.setFont("Helvetica-Bold", 18)
        c.drawString(20 * mm, H - 25 * mm, "Concrete Test Certificate")
        c.setFont("Helvetica-Oblique", 9)
        c.drawString(20 * mm, H - 32 * mm, NOTE)
        c.line(20 * mm, H - 36 * mm, W - 20 * mm, H - 36 * mm)
    doc = BaseDocTemplate(str(path), pagesize=A4, invariant=1, title=path.stem)
    doc.addPageTemplates(PageTemplate(frames=frames, onPage=heading))
    h = S["Heading3"]
    doc.build([
        _p("Project", h), _p("Jambatan Contoh Pier 2"), _p("Date of report", h), _p("25/03/2026"),
        _p("Sample", h), _p("Six cubes cast from one truck. Mix grade C30, specified strength 30 MPa."),
        _p("Curing", h), _p("Cubes were kept in a water tank at a steady temperature until testing."),
        _p("Handling", h), _p("All cubes arrived undamaged with square faces. Edges were clean and no voids were "
                              "visible. The loading faces were wiped dry before each cube was crushed."),
        _p("Fresh concrete", h), _p("Slump measured on site was 75 mm."),
        _p("Hardened concrete", h), _p("Age at test: 28 days."), _p("Mean compressive strength: 34.5 MPa."),
        _p("Mean density: 2,385 kg/m³."),
        _p("Result", h), _p("The mean strength is above the specified strength.")])


def wrong_unit(path):
    """Layout 3b: a small certificate whose slump is in cm, where mm is expected."""
    c = Canvas(str(path), pagesize=A4, invariant=1)
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(W / 2, H - 30 * mm, "CONCRETE TEST: CUBE RESULTS")
    c.setFont("Helvetica", 11)
    for i, line in enumerate((NOTE, "", "Project: Gudang Misalan Phase 1", "Report date: 27 March 2026", "",
                              "Compressive strength = 28.0 MPa", "Slump = 7.5 cm", "Age = 7 days")):
        c.drawString(30 * mm, H - (45 + 8 * i) * mm, line)
    c.save()


def site_inspection(path):
    """Layout 4: a filled-in form, small labels above boxed answers."""
    c = Canvas(str(path), pagesize=A4, invariant=1)
    c.setFillColor(colors.HexColor("#e8e8e8"))
    c.rect(15 * mm, H - 35 * mm, W - 30 * mm, 18 * mm, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(20 * mm, H - 28 * mm, "SITE INSPECTION FORM")
    c.setFont("Helvetica", 8)
    c.drawRightString(W - 20 * mm, H - 28 * mm, NOTE)

    def box(x, y, w, label, answer):
        c.rect(x * mm, H - y * mm, w * mm, 16 * mm)
        c.setFont("Helvetica", 7)
        c.drawString((x + 2) * mm, H - (y - 12) * mm, label.upper())
        c.setFont("Courier-Bold", 12)
        c.drawString((x + 2) * mm, H - (y - 4) * mm, answer)
    box(15, 55, 120, "Project name", "Menara Rekaan Car Park")
    box(135, 55, 60, "Date of report", "April 2, 2026")
    box(15, 71, 90, "Inspected by", "Inspector 7B (sample)")
    box(105, 71, 90, "Weather", "Dry, overcast")
    box(15, 87, 60, "Area inspected", "420 m²")
    box(75, 87, 60, "Defects found", "7")
    box(135, 87, 60, "Widest crack", "0.3 mm")
    box(15, 103, 180, "Action", "Seal cracks and check again in the next quarter.")
    c.save()


def survey_note(path):
    """Layout 5: a mix of prose, bullets, a small table and a sketch."""
    from reportlab.graphics.shapes import Drawing, Polygon, String
    sketch = Drawing(200, 90)
    sketch.add(Polygon([10, 10, 180, 20, 160, 80, 30, 75], fillColor=colors.HexColor("#dfeaf5"),
                       strokeColor=colors.black))
    sketch.add(String(70, 42, "Lot (not to scale)", fontSize=9))
    _simple(path, [
        _p("Survey Note", S["Heading1"]), _p(f"Project: <b>Lot Andaian 88 Boundary Survey</b> &nbsp; Issued 9-Apr-2026"),
        _p(NOTE), Spacer(1, 8),
        _p("The lot was surveyed in one visit with a total station. We took 48 survey points along the fence and "
           "across the open ground."), Spacer(1, 6),
        ListFlowable([_p("Enclosed area: 2,450.75 m²"), _p("Fence line is straight on the north side")],
                     bulletType="bullet"),
        Spacer(1, 6), _grid([["Item", "Result"], ["Mean reduced level", "14.20 m"], ["Boundary perimeter", "210.4 m"]],
                            [60 * mm, 40 * mm]),
        Spacer(1, 12), sketch])


def unseen_memo(path):
    """Layout 6, for the demo: a typewriter memo with dot leaders and the unit before the number."""
    c = Canvas(str(path), pagesize=A4, invariant=1)
    c.setFont("Courier", 11)
    rows = [("Flow (L/s)", "8.4"), ("Pressure (bar)", "2.75"), ("Power (kW)", "3.0"), ("Efficiency (%)", "71")]
    lines = ["MEMO", "", "To:      Maintenance file", "From:    Test bench 4", "Date:    Tuesday, 14 April 2026",
             "Re:      Equipment report, booster pump", "Project: Kolam Contoh Booster Set", "", NOTE, "-" * 60,
             "Readings after 30 minutes of steady running:", "",
             *[f"  {label} {'.' * (40 - len(label))} {value}" for label, value in rows],
             "", "Belt guard refitted. Nothing further to report.", "", "-- end of memo --"]
    for i, line in enumerate(lines):
        c.drawString(25 * mm, H - 30 * mm - i * 6 * mm, line)
    c.save()


def broken(path):
    path.write_bytes(b"This is a plain text file that was renamed to .pdf on purpose.\n")


def _expect(status, project="", date="", doc_type="", values=(), flags=()):
    return {"status": status, "project_name": project, "report_date": date, "doc_type": doc_type,
            "values": [dict(zip(("name", "value", "unit"), v)) for v in values], "flags_contain": list(flags)}


SAMPLES = {
    "site_investigation.pdf": (site_investigation, _expect(
        "OK", "Taman Seri Contoh Block A", "2026-03-12", "Site investigation",
        [("bearing capacity", "150", "kPa"), ("groundwater depth", "2.4", "m"), ("boreholes", "3", "count"),
         ("borehole depth", "15.0", "m")])),
    "equipment_report.pdf": (equipment_report, _expect(
        "OK", "Sungai Rekaan Pump Station", "2026-03-18", "Equipment report",
        [("flow", "12.5", "L/s"), ("pressure", "3.2", "bar"), ("power", "5.5", "kW"), ("speed", "1,450", "rpm")])),
    "concrete_test.pdf": (concrete_test, _expect(
        "OK", "Jambatan Contoh Pier 2", "2026-03-25", "Concrete test",
        [("compressive strength", "34.5", "MPa"), ("slump", "75", "mm"), ("age", "28", "days"),
         ("density", "2,385", "kg/m³")])),
    "site_inspection.pdf": (site_inspection, _expect(
        "OK", "Menara Rekaan Car Park", "2026-04-02", "Site inspection",
        [("defects", "7", "count"), ("area", "420", "m²"), ("crack width", "0.3", "mm")])),
    "survey_note.pdf": (survey_note, _expect(
        "OK", "Lot Andaian 88 Boundary Survey", "2026-04-09", "Survey note",
        [("area", "2,450.75", "m²"), ("level", "14.20", "m"), ("points", "48", "count"),
         ("perimeter", "210.4", "m")])),
    "unseen_memo.pdf": (unseen_memo, _expect(
        "OK", "Kolam Contoh Booster Set", "2026-04-14", "Equipment report",
        [("flow", "8.4", "L/s"), ("pressure", "2.75", "bar"), ("power", "3.0", "kW"), ("efficiency", "71", "%")])),
    "missing_field.pdf": (missing_field, _expect(
        "FLAGGED", "Kampung Misal Community Hall", "2026-04-02", "Site investigation",
        [("bearing capacity", "110", "kPa"), ("boreholes", "4", "count"), ("borehole depth", "12.5", "m")],
        ["groundwater depth: missing"])),
    "wrong_unit.pdf": (wrong_unit, _expect(
        "FLAGGED", "Gudang Misalan Phase 1", "2026-03-27", "Concrete test",
        [("compressive strength", "28.0", "MPa"), ("slump", "7.5", "cm"), ("age", "7", "days")],
        ["slump: unit 'cm' not allowed"])),
    "broken.pdf": (broken, _expect("ERROR", flags=["not a PDF"])),
}


def main(folder: Path = TASK_ROOT / "samples") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, (make, _) in SAMPLES.items():
        make(folder / name)
    expected = {name: exp for name, (_, exp) in SAMPLES.items()}
    (folder / "expected.json").write_text(json.dumps(expected, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(SAMPLES)} files and expected.json to {folder}")


if __name__ == "__main__":
    main()
