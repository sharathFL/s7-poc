"""Symbol table CLI. Offline: reads a symbol table file, never touches a PLC.

  python tools/symtab.py list    <table> [--filter PATTERN]     show all symbols (name, address, type)
  python tools/symtab.py resolve <table> NAME [NAME ...]        symbol -> absolute address
  python tools/symtab.py yaml    <table> [--filter PATTERN]     emit a `tags:` block with absolute addresses
                                                                (paste into a config the Go/PLC4X side reads)
  python tools/symtab.py check   <config.yaml>                  resolve every `symbol:` tag in a config

<table> is .csv, .xlsx or .json (see app/symbols.py). --filter takes a substring or a '*' wildcard.
"""
import argparse
import os
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from app.symbols import SymbolError, load_device_symbols, load_symbols, resolve_tag_dicts  # noqa: E402


def _pick(table, pattern):
    return table.search(pattern) if pattern else list(table)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("list", "yaml"):
        p = sub.add_parser(c); p.add_argument("table"); p.add_argument("--filter")
    p = sub.add_parser("resolve"); p.add_argument("table"); p.add_argument("names", nargs="+")
    p = sub.add_parser("check"); p.add_argument("config")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "check":
            cfg = yaml.safe_load(open(a.config, encoding="utf-8"))
            base = os.path.dirname(os.path.abspath(a.config))
            bad = 0
            for d in cfg.get("devices") or []:
                table = load_device_symbols(d, base)
                tags = resolve_tag_dicts(d.get("tags") or [], table)
                n = sum(1 for t in d.get("tags") or [] if t.get("symbol"))
                print(f"{d['id']}: {len(tags)} tags ({n} symbolic) OK" + (f", table {table.source} ({len(table)} symbols)" if table else ""))
            return bad
        table = load_symbols(a.table)
        if a.cmd == "list":
            for s in _pick(table, a.filter):
                print(f"{s.name:<28} {s.address:<16} {s.type:<10} {s.comment}")
        elif a.cmd == "resolve":
            for n in a.names:
                s = table.get(n)
                print(f"{s.name} -> {s.address} ({s.type})")
        elif a.cmd == "yaml":
            tags = [{"name": s.name, "type": s.type, "s7_address": s.address} for s in _pick(table, a.filter)]
            print(yaml.safe_dump({"tags": tags}, sort_keys=False, default_flow_style=None))
    except SymbolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
