"""Symbol table loader: map symbolic tag names to absolute S7 data-block addresses.

S7comm only carries absolute addresses (DB, byte, bit). The names live in the engineering project, so
we load them from an export and translate *before* any request is sent. Pure functions, no PLC I/O.

Supported files (chosen by extension):
  .csv / .tsv / .txt   header row + one symbol per row
  .xlsx                first sheet; the header row is found automatically (title rows above are skipped)
  .json                [{"name":..,"address":..,"type":..}, ...]  or  {"Name": {"address":..,"type":..}}

Columns (case-insensitive, any order, aliases accepted):
  name     : name, symbol, symbol name, tag, variable
  address  : address, db address, absolute address, s7_address, operand
  type     : type, data type, datatype
  comment  : comment, description, value        (optional)

Addresses: 'DB1.DBX 2.0', 'DB1.DBW10', '%DB1.DBD 20' (spaces allowed, normalised on load).
"""
from __future__ import annotations

import csv
import json
import os
import re
from dataclasses import dataclass
from typing import Any

from .s7types import AddressError, byte_length, parse_address

_ALIASES = {
    "name": ("name", "symbol", "symbol name", "symbolname", "tag", "tag name", "variable"),
    "address": ("address", "db address", "absolute address", "s7_address", "s7 address", "operand"),
    "type": ("type", "data type", "datatype", "data_type"),
    "comment": ("comment", "description", "value", "remark"),
}


class SymbolError(ValueError):
    pass


@dataclass(frozen=True)
class Symbol:
    name: str
    address: str   # normalised, e.g. DB1.DBX2.0
    type: str      # upper-case, e.g. BOOL, STRING[20]
    comment: str = ""


def _alias_key(name: str) -> str:
    """'Tag_Bit[0]', 'Tag_Bit_0', 'tag_bit.0' all collapse to 'tag_bit_0' for forgiving lookups."""
    return re.sub(r"[\[\].\s]+", "_", name.strip()).strip("_").lower()


def _norm_address(text: str, where: str) -> str:
    try:
        return str(parse_address(re.sub(r"\s+", "", text)))
    except AddressError as e:
        raise SymbolError(f"{where}: {e}") from None


def _norm_type(text: str, where: str) -> str:
    t = re.sub(r"\s+", "", text).upper()
    try:
        byte_length(t)
    except AddressError as e:
        raise SymbolError(f"{where}: {e}") from None
    return t


class SymbolTable:
    def __init__(self, symbols: list[Symbol], source: str = ""):
        self.source = source
        self._by_name: dict[str, Symbol] = {}
        self._by_alias: dict[str, Symbol] = {}
        for s in symbols:
            if s.name in self._by_name:
                raise SymbolError(f"{source}: duplicate symbol {s.name!r}")
            self._by_name[s.name] = s
            self._by_alias.setdefault(_alias_key(s.name), s)

    def __len__(self) -> int:
        return len(self._by_name)

    def __iter__(self):
        return iter(self._by_name.values())

    def get(self, name: str) -> Symbol:
        """Exact match first, then forgiving match (Tag_Bit[0] == Tag_Bit_0, case-insensitive)."""
        s = self._by_name.get(name) or self._by_alias.get(_alias_key(name))
        if s is None:
            raise SymbolError(f"{self.source or 'symbol table'}: unknown symbol {name!r}")
        return s

    def search(self, pattern: str) -> list[Symbol]:
        """Case-insensitive substring / glob-ish ('*' wildcard) search on names."""
        rx = re.compile(".*".join(re.escape(p) for p in pattern.lower().split("*")))
        return [s for s in self if rx.search(s.name.lower())]


def _rows_to_symbols(header: list[str], rows: list[list[Any]], source: str) -> list[Symbol]:
    idx: dict[str, int] = {}
    low = [(h or "").strip().lower() for h in header]
    for field, names in _ALIASES.items():
        for n in names:
            if n in low:
                idx[field] = low.index(n)
                break
    missing = [f for f in ("name", "address", "type") if f not in idx]
    if missing:
        raise SymbolError(f"{source}: missing column(s) {missing}; found header {header}")
    out: list[Symbol] = []
    for n, row in enumerate(rows, 1):
        cell = lambda f: ("" if idx.get(f) is None or idx[f] >= len(row) or row[idx[f]] is None  # noqa: E731
                          else str(row[idx[f]]).strip())
        name, addr, typ = cell("name"), cell("address"), cell("type")
        if not (name or addr or typ):
            continue  # blank row
        where = f"{source} row {n} ({name or '?'})"
        if not name or not addr or not typ:
            raise SymbolError(f"{where}: name, address and type are all required")
        out.append(Symbol(name, _norm_address(addr, where), _norm_type(typ, where), cell("comment")))
    return out


def _find_header(rows: list[list[Any]], source: str) -> int:
    """Index of the first row that has name+address+type columns (skips title rows above the table)."""
    for i, r in enumerate(rows):
        low = {(str(c) if c is not None else "").strip().lower() for c in r}
        if all(any(a in low for a in _ALIASES[f]) for f in ("name", "address", "type")):
            return i
    raise SymbolError(f"{source}: no header row with name/address/type columns found")


def _load_csv(path: str) -> list[Symbol]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        text = fh.read()
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(text.splitlines(), dialect))
    h = _find_header(rows, path)
    return _rows_to_symbols(rows[h], rows[h + 1:], path)


def _load_xlsx(path: str) -> list[Symbol]:
    try:
        import openpyxl
    except ImportError:
        raise SymbolError(f"{path}: reading .xlsx needs openpyxl (pip install openpyxl) or export to CSV") from None
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()
    h = _find_header(rows, path)
    return _rows_to_symbols([str(c) if c is not None else "" for c in rows[h]], rows[h + 1:], path)


def _load_json(path: str) -> list[Symbol]:
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, dict):
        raw = [{"name": k, **v} for k, v in raw.items()]
    if not isinstance(raw, list):
        raise SymbolError(f"{path}: expected a JSON list or object")
    header = ["name", "address", "type", "comment"]
    rows = [[d.get("name"), d.get("address"), d.get("type"), d.get("comment")] for d in raw]
    return _rows_to_symbols(header, rows, path)


def load_symbols(path: str) -> SymbolTable:
    if not os.path.isfile(path):
        raise SymbolError(f"symbol table not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext in (".csv", ".tsv", ".txt"):
        syms = _load_csv(path)
    elif ext in (".xlsx", ".xlsm"):
        syms = _load_xlsx(path)
    elif ext == ".json":
        syms = _load_json(path)
    else:
        raise SymbolError(f"{path}: unsupported symbol table format {ext!r} (use .csv, .xlsx or .json)")
    if not syms:
        raise SymbolError(f"{path}: no symbols found")
    return SymbolTable(syms, path)


def resolve_tag_dicts(tags: list[dict], table: SymbolTable | None) -> list[dict]:
    """Resolve `symbol:` entries in raw YAML tag dicts to s7_address/type. Returns new dicts.

    Rules: `symbol` -> s7_address (+ type unless given, name unless given). An explicit s7_address or type
    on the tag wins over the table, but a type that disagrees in size with the table is an error."""
    out: list[dict] = []
    for t in tags:
        t = dict(t)
        sym = t.get("symbol")
        if sym:
            if table is None:
                raise SymbolError(f"tag {t.get('name') or sym!r}: uses symbol {sym!r} but the device has no symbol_table")
            s = table.get(sym)
            if t.get("s7_address") and _norm_address(t["s7_address"], f"tag {sym}") != s.address:
                raise SymbolError(f"tag {sym!r}: s7_address {t['s7_address']} conflicts with symbol table {s.address}")
            t["s7_address"] = s.address
            if t.get("type"):
                if byte_length(str(t["type"])) != byte_length(s.type):
                    raise SymbolError(f"tag {sym!r}: type {t['type']} differs in size from symbol table type {s.type}")
            else:
                t["type"] = s.type
            t.setdefault("name", s.name)
        out.append(t)
    return out


def load_device_symbols(device: dict, base_dir: str | None) -> SymbolTable | None:
    """Load the device's `symbol_table:` (path relative to the config file) if it has one."""
    p = device.get("symbol_table")
    if not p:
        return None
    if base_dir and not os.path.isabs(p):
        p = os.path.join(base_dir, p)
    return load_symbols(p)
