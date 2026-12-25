"""Adversarial drafts. Each case names the check that must fail, or none for a draft that is fine."""
import pytest

from kcommon.records import KeyValue, Record, row_to_record
from report_drafter import SECTIONS, check_code, docx_reader, inputs
from report_drafter.docx_reader import ReadBack
from report_drafter.inputs import written_date
from report_drafter.plant_errors import good_draft
from report_drafter.render import render

VALUES, UNITS, NUMBERS = "Every input value", "Units match", "No number that"
HEADINGS, LEFTOVER, IDENTITY = "Headings present", "No leftover", "Project, document"


def back(record, sections):
    pairs = [(h, sections[k]) for k, h in SECTIONS.items() if k in sections]
    return ReadBack(sections=pairs, everything="\n".join(t for _, t in pairs),
                    details={"Project": record.project_name, "Document type": record.doc_type,
                             "Date": written_date(record.report_date)},
                    values=[(v.name, v.value or inputs.NOT_PROVIDED, v.unit) for v in record.values]
                    or [(inputs.NOT_PROVIDED, "", "")])


def failed(record, **changes):
    items = check_code.check(record, back(record, {**good_draft(record), **changes}))
    return [i.name for i in items if not i.passed]


def has(names, *starts):
    return all(any(n.startswith(s) for n in names) for s in starts)


FINE = [
    "The flow is 1200 L/s. The pressure is 75.0 bar. The number of units installed is 4.",
    "The flow is 1,200 L/s. The pressure is 75 bar. Units installed: 4.",
    "The flow is 1200L/s. The pressure is 75.0bar. There are 4 units installed.",
    "The flow is 1200 L / s; the pressure is 75 bar; units installed: 4 count.",
    "The flow and pressure were 1200 L/s and 75.0 bar. Units installed: 4.",
    "A flow of 1200 L/s was recorded at a pressure of 75.0 bar, with 4 units installed.",
    "On 8 January 2026 the flow was 1200 L/s. In January 2026 the pressure was 75 bar. Block 7 has 4 units installed.",
    "The FLOW is 1200\u00a0L/s. The pressure is 75.0 bar (gauge reading). Units installed: 4.",
    "The flow is 1200 L/s.\nThe pressure is 75.0 bar.\nUnits installed: 4.",
]


@pytest.mark.parametrize("text", FINE)
def test_fine_drafts_pass(record, text):
    assert failed(record, key_results=text) == []


REST = " Units installed: 4."
BAD = [
    ("swapped, separate sentences", "The flow is 75.0 L/s. The pressure is 1200 bar." + REST, [VALUES]),
    ("swapped with their units", "The flow is 75.0 bar. The pressure is 1200 L/s." + REST, [VALUES]),
    ("swapped in one sentence", "The flow is 75 bar and the pressure is 1200 L/s." + REST, [VALUES]),
    ("swapped, respectively", "The pressure and flow were 1200 L/s and 75 bar respectively." + REST, [VALUES]),
    ("too tangled to pair", "Flow, pressure and units installed were 1200 L/s and 75 bar." + REST, [VALUES]),
    ("right once, wrong elsewhere", "The flow is 1200 L/s. The pressure is 75 bar. The flow is 75 L/s." + REST,
     [VALUES, UNITS]),
    ("value left out", "The flow is 1200 L/s." + REST, [VALUES]),
    ("wrong value", "The flow is 1300 L/s. The pressure is 75.0 bar." + REST, [NUMBERS, VALUES]),
    ("ten times too big", "The flow is 12,000 L/s. The pressure is 75.0 bar." + REST, [NUMBERS]),
    ("wrong unit", "The flow is 1200 L/min. The pressure is 75.0 bar." + REST, [UNITS]),
    ("unit case", "The flow is 1200 l/s. The pressure is 75.0 Bar." + REST, [UNITS]),
    ("unit extended", "The flow is 1200 L/s per pump. The pressure is 75.0 bar." + REST, [UNITS]),
    ("unit extended with slash", "The flow is 1200 L/s/m2. The pressure is 75.0 bar." + REST, [UNITS]),
    ("unit dropped", "The flow is 1200. The pressure is 75.0 bar." + REST, [UNITS]),
    ("unit given to a count", "The flow is 1200 L/s. The pressure is 75.0 bar. Units installed: 4 m.", [UNITS]),
    ("percent given to a count", "The flow is 1200 L/s. The pressure is 75.0 bar. Units installed: 4%.", [UNITS]),
    ("multiplier", "The flow is 1200 L/s. The pressure is 75.0 bar. Units installed: 4 thousand.", [UNITS]),
    ("power", "The flow is 1200 L/s. The pressure is 75.0³ bar." + REST, [UNITS]),
    ("negative", "The flow is -1200 L/s. The pressure is 75.0 bar." + REST, [NUMBERS]),
    ("negative, long dash", "The flow is \u20131200 L/s. The pressure is 75.0 bar." + REST, [NUMBERS]),
    ("negative, in words", "The flow is minus 1200 L/s. The pressure is 75.0 bar." + REST, [NUMBERS]),
    ("range", "The flow is 1100-1200 L/s. The pressure is 75.0 bar." + REST, [NUMBERS]),
    ("qualified", "The flow is more than 1200 L/s. The pressure is 75.0 bar." + REST, [VALUES]),
    ("qualified by symbol", "The flow is ~1200 L/s. The pressure is 75.0 bar." + REST, [VALUES]),
]


@pytest.mark.parametrize("text,expected", [b[1:] for b in BAD], ids=[b[0] for b in BAD])
def test_bad_key_results_fail(record, text, expected):
    assert has(failed(record, key_results=text), *expected)


INVENTED = ["A safety factor of 2.75 was achieved.", "Efficiency was 92%.", "Efficiency was 92 percent.",
            "A gap of 75mm and 30mm was seen.", "See borehole BH3.", "The loss was .5 bar.", "The loss was 3,5 bar.",
            "The load was 1e3 kN.", "The range was 10\u201320 bar.", "Three pumps were noisy.",
            "Twenty-eight days passed.", "The pipe was half full.", "It was about 7½ bar.", "There were 8 pumps.",
            "The date was 9 January 2026.", "The date was 8 February 2026.", "Work ends in 2027.", "Block 8 was seen.",
            "The depth was 7 m."]


@pytest.mark.parametrize("sentence", INVENTED)
def test_invented_numbers_fail(record, sentence):
    names = failed(record, observations=f"No other observations were supplied. {sentence}")
    assert has(names, NUMBERS)


def test_number_hidden_with_an_invisible_character(record):
    assert has(failed(record, observations="No observations supplied. The loss was 2\u200b5 bar."), NUMBERS)


def test_input_number_without_its_field_name_fails(record):
    assert has(failed(record, observations="The highest reading was 75 bar in this set."), VALUES)


def test_same_unit_swap_is_caught():
    r = inputs.tidy(Record(project_name="Example", report_date="2026-01-08", doc_type="Site investigation", values=[
        KeyValue(name="Bearing capacity", value="150", unit="kPa"),
        KeyValue(name="Design load", value="100", unit="kPa")]))
    assert failed(r) == []
    assert has(failed(r, key_results="The bearing capacity is 100 kPa and the design load is 150 kPa."), VALUES)
    assert has(failed(r, observations="The design load of 150 kPa was noted in the inputs."), VALUES)


def test_overlapping_names_negative_and_spaced_units():
    r = inputs.tidy(Record(project_name="Example", report_date="2026-01-08", doc_type="Survey note", values=[
        KeyValue(name="level", value="-2.5", unit="m"), KeyValue(name="water_level", value="3", unit="m"),
        KeyValue(name="area", value="640", unit="m²"), KeyValue(name="moment", value="12", unit="kN m")]))
    good = "The level is \u22122.5 m. The water level is 3 m. The area is 640 m2. The moment is 12 kN·m."
    assert failed(r, key_results=good) == []
    assert has(failed(r, key_results=good.replace("\u22122.5", "2.5")), NUMBERS)
    assert has(failed(r, key_results=good.replace("640 m2", "640 m")), UNITS)
    assert has(failed(r, key_results=good.replace("640 m2", "640 m3")), UNITS)
    assert has(failed(r, key_results=good.replace("12 kN·m", "12 kN")), UNITS)


@pytest.mark.parametrize("project,doc_type,cells", [
    ("Taman Seri Contoh Block A", "Site investigation",
     ["bearing capacity | 150 | kPa", "groundwater depth | 2.4 | m", "boreholes | 3 | count", "borehole depth | 15.0 | m"]),
    ("Sungai Rekaan Pump Station", "Equipment report",
     ["flow | 12.5 | L/s", "pressure | 3.2 | bar", "speed | 1,450 | rpm", "efficiency | 71 | %"]),
    ("Jambatan Contoh Pier 2", "Concrete test",
     ["compressive strength | 34.5 | MPa", "slump | 75 | mm", "age | 28 | days", "density | 2,385 | kg/m³"]),
    ("Menara Rekaan Car Park", "Site inspection",
     ["defects | 7 | count", "area | 420 | m²", "crack width | 0.3 | mm", "crack_length | 2 | m"]),
    ("Lot Andaian 88 Boundary Survey", "Survey note",
     ["area | 2,450.75 | m²", "level | 14.20 | m", "points | 48 | count", "perimeter | 210.4 | m"]),
])
def test_rows_like_those_from_task_2(project, doc_type, cells):
    r = inputs.tidy(row_to_record({"project_name": project, "report_date": "2026-04-09", "doc_type": doc_type,
                                   **{f"value_{i}": c for i, c in enumerate(cells, 1)}}))
    assert failed(r) == []
    first, second = r.values[:2]
    text = good_draft(r)["key_results"].replace(f" {first.value} ", " @ ").replace(f" {second.value} ", f" {first.value} ")
    assert has(failed(r, key_results=text.replace("@", second.value)), VALUES)


def test_project_name_number_does_not_excuse_a_result():
    r = inputs.tidy(Record(project_name="150 kPa Tank Farm", report_date="2026-01-08", doc_type="Site investigation",
                           values=[KeyValue(name="Bearing capacity", value="200", unit="kPa")]))
    assert failed(r) == []
    text = "The bearing capacity is 200 kPa. The bearing capacity is 150 kPa."
    assert has(failed(r, key_results=text), NUMBERS)


def test_headings(record):
    good = back(record, good_draft(record))

    def names(sections):
        good_copy = ReadBack(**{**good.__dict__, "sections": sections})
        return [i.name for i in check_code.check(record, good_copy) if not i.passed]

    s = good.sections
    assert names(s) == []
    assert has(names(s[:2] + s[3:]), HEADINGS)            # missing
    assert has(names(s + [s[2]]), HEADINGS)               # twice
    assert has(names([s[1], s[0], *s[2:]]), HEADINGS)     # wrong order
    assert has(names(s + [("Conclusions", "All is well here.")]), HEADINGS)


@pytest.mark.parametrize("text", ["", "  ", "Not provided.", "N/A", "-", "None", "Fine."])
def test_empty_section(record, text):
    assert has(failed(record, observations=text), HEADINGS)


@pytest.mark.parametrize("text", ["Water was {{seen}} here today.", "No notes, TBC by the team.",
                                  "The **pump** ran all day.", "[insert notes here] for the pump"])
def test_leftovers(record, text):
    assert has(failed(record, observations=text), LEFTOVER)


def test_illustrative_and_identity(record):
    assert has(failed(record, limitations="A person must review this report."), "Limitations says")
    assert has(failed(record, project_summary="This report covers the equipment report."), IDENTITY)
    wrong = good_draft(record)["project_summary"].replace("8 January", "9 January")
    assert has(failed(record, project_summary=wrong), IDENTITY, NUMBERS)


def test_blank_and_absent_values():
    base = dict(project_name="Example", report_date="2026-01-08", doc_type="Survey note")
    blank = inputs.tidy(Record(**base, values=[KeyValue(name="Area", value="", unit="m2"),
                                               KeyValue(name="Level", value="3", unit="m")]))
    assert failed(blank) == []
    assert has(failed(blank, key_results="The level is 3 m."), VALUES)
    assert has(failed(blank, key_results="The area is not provided. The level is not provided."), VALUES)
    empty = inputs.tidy(Record(**base))
    assert failed(empty) == []


def test_checks_the_saved_file_not_the_draft(record, tmp_path):
    path = tmp_path / "r.docx"
    render(record, good_draft(record), "Needs review", "a", "b", path)
    assert all(i.passed for i in check_code.check(record, docx_reader.read(path)))
    from docx import Document
    doc = Document(str(path))
    cell = next(c for t in doc.tables for row in t.rows for c in row.cells if c.text == "1200")
    cell.paragraphs[0].runs[0].text = "1300"
    doc.save(str(path))
    assert has([i.name for i in check_code.check(record, docx_reader.read(path)) if not i.passed], "Values table")


@pytest.mark.parametrize("value,unit", [("150", "kN/m²"), ("12.5", "l/s"), ("12.5", "litres per second"),
                                        ("1450", "RPM"), ("45", "m3/hr"), ("420", "sq m"), ("71", "percent")])
def test_units_written_the_way_task_2_allows(value, unit):
    from kcommon.records import KeyValue, Record
    from report_drafter import inputs
    from report_drafter.check_code import _Scan
    r = inputs.tidy(Record(project_name="P", report_date="2026-01-08", doc_type="Equipment report",
                           values=[KeyValue(name="reading", value=value, unit=unit)]))
    good = _Scan(r, [f"The reading is {value} {unit}."])
    assert not (good.values or good.units or good.invented)
    assert _Scan(r, [f"The reading is {value} bar."]).units
