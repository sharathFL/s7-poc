import json
import textwrap

import pytest
import yaml

from app.config import load_config, parse_config
from app.symbols import SymbolError, load_symbols, resolve_tag_dicts

CSV = textwrap.dedent("""\
    Name,Address,Data Type,Comment
    Tag_Bit[0],DB1.DBX 2.0,BOOL,sim
    Tag_Int[0],DB1.DBW 10,int,
    Tag_Real[0],%DB1.DBD 40,REAL,
    Motor.Name,DB2.DBB 0,STRING[10],
    """)


@pytest.fixture
def csv_path(tmp_path):
    p = tmp_path / "sym.csv"; p.write_text(CSV); return str(p)


def test_csv_normalises_address_and_type(csv_path):
    t = load_symbols(csv_path)
    assert len(t) == 4
    assert t.get("Tag_Bit[0]").address == "DB1.DBX2.0"
    assert t.get("Tag_Int[0]").type == "INT"
    assert t.get("Tag_Real[0]").address == "DB1.DBD40"


def test_forgiving_lookup(csv_path):
    t = load_symbols(csv_path)
    assert t.get("tag_bit_0").address == "DB1.DBX2.0"   # brackets/underscore/case interchangeable
    with pytest.raises(SymbolError, match="unknown symbol"):
        t.get("nope")


def test_xlsx_with_title_rows(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append([None, "Title row"]); ws.append([])
    ws.append(["Sl No", "DB Address", "Symbol Name", "Data Type", "Value"])
    ws.append([1, "DB1.DBX 2.0", "Tag_Bit[0]", "BOOL", "Simulated"])
    p = tmp_path / "t.xlsx"; wb.save(p)
    assert load_symbols(str(p)).get("Tag_Bit[0]").address == "DB1.DBX2.0"


def test_json_both_shapes(tmp_path):
    a = tmp_path / "a.json"; a.write_text(json.dumps([{"name": "X", "address": "DB1.DBW0", "type": "INT"}]))
    b = tmp_path / "b.json"; b.write_text(json.dumps({"X": {"address": "DB1.DBW0", "type": "INT"}}))
    assert load_symbols(str(a)).get("X").address == load_symbols(str(b)).get("X").address == "DB1.DBW0"


@pytest.mark.parametrize("bad,msg", [
    ("Name,Address,Type\nA,M0.0,BOOL\n", "unsupported S7 address"),
    ("Name,Address,Type\nA,DB1.DBW0,FOO\n", "unsupported datatype"),
    ("Name,Address,Type\nA,DB1.DBW0,INT\nA,DB1.DBW2,INT\n", "duplicate"),
    ("Name,Address,Type\nA,,INT\n", "required"),
    ("Foo,Bar\n1,2\n", "no header"),
])
def test_bad_tables(tmp_path, bad, msg):
    p = tmp_path / "b.csv"; p.write_text(bad)
    with pytest.raises(SymbolError, match=msg):
        load_symbols(str(p))


def test_resolve_tags(csv_path):
    t = load_symbols(csv_path)
    out = resolve_tag_dicts([{"symbol": "Tag_Int[0]"}, {"name": "x", "type": "REAL", "s7_address": "DB9.DBD0"}], t)
    assert out[0] == {"symbol": "Tag_Int[0]", "s7_address": "DB1.DBW10", "type": "INT", "name": "Tag_Int[0]"}
    assert out[1]["s7_address"] == "DB9.DBD0"
    with pytest.raises(SymbolError, match="differs in size"):
        resolve_tag_dicts([{"symbol": "Tag_Int[0]", "type": "DINT"}], t)
    with pytest.raises(SymbolError, match="conflicts"):
        resolve_tag_dicts([{"symbol": "Tag_Int[0]", "s7_address": "DB1.DBW12"}], t)
    with pytest.raises(SymbolError, match="no symbol_table"):
        resolve_tag_dicts([{"symbol": "Tag_Int[0]"}], None)


def test_config_relative_table_path(tmp_path, csv_path):
    cfg = {"devices": [{"id": "d", "ip": "1.1.1.1", "symbol_table": "sym.csv",
                        "tags": [{"symbol": "Tag_Real[0]", "name": "temp"}, {"symbol": "Tag_Bit[0]"}]}]}
    (tmp_path / "devices.yaml").write_text(yaml.safe_dump(cfg))
    c = load_config(str(tmp_path / "devices.yaml"))
    assert [(t.name, t.s7_address, t.type) for t in c.devices[0].tags] == [
        ("temp", "DB1.DBD40", "REAL"), ("Tag_Bit[0]", "DB1.DBX2.0", "BOOL")]


def test_plain_absolute_config_unchanged():
    c = parse_config({"devices": [{"id": "d", "ip": "x", "tags": [{"name": "t", "type": "INT", "s7_address": "DB1.DBW0"}]}]})
    assert c.devices[0].tags[0].s7_address == "DB1.DBW0"
