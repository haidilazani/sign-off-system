import pytest

from file_extraction.dates import meanings_of
from file_extraction.doc_types import DOC_TYPES
from file_extraction.extract import SYSTEM, Extraction
from file_extraction.validate import validate

TEXT = """Site investigation. Project: Taman Contoh. Report date: 12 March 2026.
Allowable bearing capacity 150 kPa. Groundwater was met at 2.4 m.
Boreholes drilled: 3. Deepest borehole 15.0 m. Page 7."""


def reading(**changes):
    base = dict(project_name="Taman Contoh", report_date="12 March 2026", doc_type="Site investigation", unsure=False,
                values=[dict(name="bearing capacity", value="150", unit="kPa"),
                        dict(name="groundwater depth", value="2.4", unit="m"),
                        dict(name="boreholes", value="3", unit="count")])
    return Extraction.model_validate({**base, **changes})


def with_value(name, value, unit):
    values = [v.model_dump() for v in reading().values if v.name != name]
    return reading(values=values + [dict(name=name, value=value, unit=unit)])


def flags(found, text=TEXT):
    return validate(found, text).flags


def test_clean_reading_has_no_flags():
    out = validate(reading(), TEXT)
    assert out.flags == [] and out.report_date == "2026-03-12"
    assert [v.pack() for v in out.values] == ["bearing capacity | 150 | kPa", "groundwater depth | 2.4 | m",
                                              "boreholes | 3 | count"]


@pytest.mark.parametrize("name,value,unit,flag", [
    ("bearing capacity", "175", "kPa", "175 does not appear"),
    ("bearing capacity", "0.15", "MPa", "not allowed"),               # converted by the model
    ("bearing capacity", "150", "", "unit missing"),
    ("bearing capacity", "150 bar", "kPa", "not a single number"),
    ("bearing capacity", "15.0", "kPa", "not next to the unit"),
    ("groundwater depth", "15.0", "m", "not labelled as groundwater"),  # right unit, wrong number
    ("boreholes", "7", "count", "not labelled as boreholes"),
    ("boreholes", "2.4", "count", "not a whole number"),
    ("boreholes", "", "count", "boreholes: missing"),
    ("pile length", "15.0", "m", "not an expected value"),
])
def test_bad_value_is_flagged_and_left_alone(name, value, unit, flag):
    out = validate(with_value(name, value, unit), TEXT)
    assert any(flag in f for f in out.flags), out.flags
    assert not value or any((v.value, v.unit) == (value, unit) for v in out.values)


def test_allowed_but_wrong_unit_is_caught_in_the_text():
    text = "Equipment report. Project: P. Date 2026-03-01. Flow 12.5 L/s, pressure 3.2 bar, power 5.5 kW."
    found = Extraction(project_name="P", report_date="2026-03-01", doc_type="Equipment report", unsure=False,
                       values=[dict(name="flow", value="12.5", unit="m3/h"), dict(name="pressure", value="3.2", unit="bar"),
                               dict(name="power", value="5.5", unit="kW")])
    assert flags(found, text) == ["flow: 12.5 is not next to the unit 'm3/h' in the document"]


@pytest.mark.parametrize("shown,unit,ok", [
    ("Area 420 m²", "m2", True), ("Area 420m2", "m²", True), ("Area (m²): 420", "m2", True),
    ("Area 420 m\nCrack", "m2", False), ("Area 420 mm", "m2", False), ("Area 1,420 m²", "m2", False),
])
def test_unit_matching(shown, unit, ok):
    text = f"Project P 2026-03-01. {shown}. 7 defects. Crack 0.3 mm"
    found = Extraction(project_name="P", report_date="2026-03-01", doc_type="site_inspection", unsure=False,
                       values=[dict(name="area", value="420", unit=unit), dict(name="defects", value="7", unit="count"),
                               dict(name="crack width", value="0.3", unit="mm")])
    assert (flags(found, text) == []) is ok


def test_short_unit_does_not_match_a_longer_one():
    assert any("not next to the unit" in f for f in flags(reading(), TEXT.replace("2.4 m.", "2.4 mm.")))


def test_missing_extra_and_repeated_values():
    three = [v.model_dump() for v in reading().values]
    few = validate(reading(values=three[:1]), TEXT).flags
    assert {"groundwater depth: missing", "boreholes: missing"} <= set(few) and any("only 1 values" in f for f in few)
    many = validate(reading(values=three * 2), TEXT)
    assert len(many.values) == 5 and any("6 values found" in f for f in many.flags)
    assert any("more than once" in f for f in many.flags)


def test_project_type_and_unsure():
    assert flags(reading(project_name="Taman Lain")) == ["project name: not found in the document"]
    assert flags(reading(project_name="")) == ["project name: missing"]
    assert flags(reading(project_name="TAMAN  contoh")) == []
    unknown = validate(reading(doc_type="Invoice"), TEXT)
    assert unknown.doc_type == "Invoice" and "document type: Invoice is not a known type" in unknown.flags
    assert flags(reading(unsure=True, unsure_reason="two dates")) == ["model was unsure: two dates"]


@pytest.mark.parametrize("raw,n", [
    ("12 March 2026", 1), ("12th March, 2026", 1), ("March 12, 2026", 1), ("12-Mar-2026", 1), ("2026-03-12", 1),
    ("Thursday, 12 March 2026", 1), ("25/03/2026", 1), ("03/25/2026", 1), ("05/05/2026", 1), ("03/04/2026", 2),
    ("03.04.2026", 2), ("March 2026", 0), ("12/03/26", 0), ("31 February 2026", 0), ("soon", 0),
])
def test_date_meanings(raw, n):
    assert len(meanings_of(raw)) == n


def test_ambiguous_date_is_never_guessed():
    text = TEXT.replace("12 March 2026", "03/04/2026")
    as_written = validate(reading(report_date="03/04/2026"), text)
    assert as_written.report_date == "03/04/2026" and "ambiguous" in as_written.flags[0]
    guessed = validate(reading(report_date="2026-04-03"), text)  # the model hid the ambiguity
    assert guessed.report_date == "" and "'03/04/2026' is ambiguous" in guessed.flags[0]


def test_date_problems():
    assert "not found" in flags(reading(report_date="13 March 2026"))[0]
    assert "cannot read" in flags(reading(report_date="March 2026"))[0]
    assert flags(reading(report_date="")) == ["report date: missing"]
    assert validate(reading(report_date="2026-03-12"), TEXT).flags == []


def test_prompt_names_every_type_and_field():
    for t in DOC_TYPES:
        assert t.name in SYSTEM and all(f'"{f.name}"' in SYSTEM for f in t.fields)


def test_reply_shape_is_tolerant_but_needs_unsure():
    e = Extraction.model_validate({"project_name": None, "unsure": False, "values": [{"name": "a", "value": 1.5}]})
    assert e.project_name == "" and e.values[0].value == "1.5"
    with pytest.raises(ValueError):
        Extraction.model_validate({"project_name": "x"})


def one(doc_type, name, value, unit, text):
    """Flags about a single value, with everything else left out."""
    found = reading(doc_type=doc_type, values=[dict(name=name, value=value, unit=unit)])
    return [f for f in flags(found, "Project: Taman Contoh. Report date: 12 March 2026. " + text) if f.startswith(name)
            and not f.endswith("missing")]


@pytest.mark.parametrize("doc_type,name,value,unit,text", [
    ("Site investigation", "bearing capacity", "150", "kN/m\u00b2", "Bearing capacity 150 kN/m\u00b2."),
    ("Site investigation", "groundwater depth", "2.4", "m", "Water strike at 2.4 m."),
    ("Site investigation", "boreholes", "3", "count", "The works comprised 3 BHs."),
    ("Site investigation", "boreholes", "3", "no.", "Boreholes: 3 no."),
    ("Site investigation", "boreholes", "3", "", "Boreholes drilled: 3"),
    ("Site investigation", "boreholes", "3", "Boreholes", "We drilled 3 boreholes."),
    ("Equipment report", "flow", "12.5", "l/s", "Flow 12.5 l/s."),
    ("Equipment report", "flow", "12.5", "L/s", "Flow 12.5 l/s."),
    ("Equipment report", "flow", "45", "m3/hr", "Flow: 45 m3/hr"),
    ("Equipment report", "speed", "1450", "RPM", "Speed 1450 RPM"),
    ("Equipment report", "power", "5.5", "kW", "Power 5.5kW"),
    ("Equipment report", "power", "5.5 kW", "kW", "Power 5.5 kW"),
    ("Concrete test", "age", "28", "days", "Mean 28-day compressive strength 34.5 MPa."),
    ("Concrete test", "compressive strength", "34.5", "MPa", "Specified strength 30 MPa, measured mean 34.5 MPa."),
    ("Concrete test", "compressive strength", "34.5", "MPa", "Mean strength at 28 days: 34.5 MPa (specified 30 MPa)."),
    ("Site inspection", "area", "420", "sq m", "Area inspected 420 sq m."),
    ("Survey note", "level", "14.20", "m", "Mean RL 14.20 m."),
    ("Survey note", "points", "48", "count", "48 stations were observed."),
])
def test_correct_values_in_everyday_wording_pass(doc_type, name, value, unit, text):
    assert one(doc_type, name, value, unit, text) == []


@pytest.mark.parametrize("doc_type,name,value,unit,text,why", [
    ("Concrete test", "compressive strength", "30", "MPa", "Specified strength 30 MPa. Mean strength 34.5 MPa.",
     "labelled 'specified'"),
    ("Equipment report", "flow", "12.5", "m3/h", "Flow 12.5 L/s.", "not next to the unit"),
    ("Survey note", "level", "3.1", "m", "An early start. Fence height 3.1 m.", "not labelled"),
    ("Site inspection", "area", "420", "m2", "Crack 420 mm.", "not next to the unit"),
    ("Site investigation", "boreholes", "3", "m", "Boreholes: 3 m apart.", "not allowed"),
])
def test_wrong_values_in_everyday_wording_are_flagged(doc_type, name, value, unit, text, why):
    assert any(why in f for f in one(doc_type, name, value, unit, text))
