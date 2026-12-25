"""Loading, validation and the generated template files."""

import json
from dataclasses import asdict

import jsonschema
import pytest
from openpyxl import load_workbook

from calculator import StopParams
from planned_stop import build
from planned_stop.dataset import DatasetError, from_payload, load_dataset
from planned_stop.schema import EXAMPLE_SKUS, PARAM_FIELDS, SKU_FIELDS

HEADER = "id,name,daily_demand,current_stock,shelf_life_days,demand_multiplier,alt_supply,abc_class\n"


def load_text(tmp_path, text: str, name="skus.csv"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return load_dataset(path)


def test_schema_defaults_match_the_dataclass():
    assert {f.name: f.default for f in PARAM_FIELDS} == asdict(StopParams())


@pytest.mark.parametrize("path", build.TEXT_FILES, ids=lambda p: p.name)
def test_generated_files_are_up_to_date(path):
    assert path.read_text(encoding="utf-8") == build.TEXT_FILES[path](), "run: python -m planned_stop.build"


def test_excel_template_is_up_to_date():
    def cells(book):
        return {s.title: [[None if c.value == "" else c.value for c in row] for row in s.iter_rows()] for s in book.worksheets}
    assert cells(load_workbook(build.WORKBOOK)) == cells(build.workbook()), "run: python -m planned_stop.build"


def test_every_template_format_gives_the_same_dataset():
    sources = [build.WORKBOOK, build.TEMPLATE_DIR, build.TEMPLATE_DIR / "example.json"]
    loaded = [load_dataset(s) for s in sources]
    assert loaded[0] == loaded[1] == loaded[2]
    assert not loaded[0].issues and len(loaded[0].skus) == len(EXAMPLE_SKUS)


def test_filled_in_excel_file_loads(tmp_path):
    book = load_workbook(build.WORKBOOK)
    book["Parameters"]["B2"] = 21
    row = ["00042", "Nước mắm 500ml", 120.5, 300, 270, None, None, None, "ignored"]
    for col, value in enumerate(row, 1):
        book["SKUs"].cell(5, col, value)
    path = tmp_path / "mine.xlsx"
    book.save(path)
    data = load_dataset(path)
    assert not data.issues and data.params.stop_days == 21
    last = data.skus[-1]
    assert (last.id, last.name, last.demand_multiplier, last.alt_supply, last.abc_class) == \
           ("00042", "Nước mắm 500ml", 1.0, 0.0, "B")


def test_json_schema_accepts_the_example_and_rejects_bad_input():
    schema = json.loads((build.TEMPLATE_DIR / "input.schema.json").read_text())
    example = json.loads((build.TEMPLATE_DIR / "example.json").read_text())
    jsonschema.validate(example, schema)
    example["skus"][0]["daily_demand"] = -1
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(example, schema)


def test_file_saved_from_excel_with_byte_order_mark(tmp_path):
    data = load_text(tmp_path, "\ufeff" + HEADER + "1,A,500,0,180,1,0,A\n")
    assert len(data.skus) == 1 and not data.issues


def test_blank_optional_cells_use_defaults(tmp_path):
    s = load_text(tmp_path, HEADER + "1,A,500,0,180,,,\n").skus[0]
    assert (s.demand_multiplier, s.alt_supply, s.abc_class) == (1.0, 0.0, "B")


def test_every_problem_is_reported_with_its_place(tmp_path):
    data = load_text(tmp_path, HEADER + "1,A,-5,0,1.5,0,0,Z\n2,,5,0,90,1,0,A\n3,Good,5,0,90,1,0,A\n")
    assert [s.id for s in data.skus] == [3]
    assert {(i.where, i.field) for i in data.errors} == {
        ("SKU row 2", "daily_demand"), ("SKU row 2", "shelf_life_days"), ("SKU row 2", "demand_multiplier"),
        ("SKU row 2", "abc_class"), ("SKU row 3", "name")}


def test_unknown_columns_and_repeated_codes_are_warnings(tmp_path):
    data = load_text(tmp_path, "id,name,demand,daily_demand,current_stock,shelf_life_days\n7,A,1,5,0,90\n7,B,1,5,0,90\n")
    assert len(data.skus) == 2 and not data.errors
    assert {i.field for i in data.issues} == {"demand", "id"}


def test_misspelt_parameter_is_not_silently_dropped():
    data = from_payload({"params": {"stop_day": 30}, "skus": [EXAMPLE_SKUS[0]]})
    assert [i.field for i in data.issues] == ["stop_day"]


@pytest.mark.parametrize("name,text", [("a.csv", ""), ("a.csv", "x,y\n1,2\n"), ("a.json", "{"), ("a.txt", "hi"),
                                       ("a.xlsx", "not excel"), ("a.json", '{"skus": []}')])
def test_unreadable_files_give_a_clear_error(tmp_path, name, text):
    with pytest.raises(DatasetError):
        load_text(tmp_path, text, name)
