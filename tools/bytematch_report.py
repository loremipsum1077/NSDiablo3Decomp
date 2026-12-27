#!/usr/bin/env python3
"""Write the progress report ByteMatch (https://bytematch.dev) reads from CI.

  python3 tools/bytematch_report.py                write build/<version>/report.json
  python3 tools/bytematch_report.py --output FILE  write it somewhere else

objdiff-cli makes this report by comparing objects, which needs the game's own code. CI has
no game files, so this fills in objdiff's report format (version 2) from the committed
inventory instead. It repeats the O labels; it does not check them again.

Inputs, for the version in tools/config.toml:
  data/<version>/functions.csv        Address,Quality,Size,Name (O = matching)
  data/<version>/function_files.csv   owner file per function; each file is one unit

L (excluded library) rows are left out, as in the README. A function that is not O counts as
0% because the inventory has no partial score. Data is not measured.

A unit is complete ("fully linked") when all its functions match: the build links only code
compiled from source, never the game's own objects. It does not mean that the unit's data or
the whole linked file is identical to the original.
"""
import argparse
import collections
import csv
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from progress_graphic import AREAS  # noqa: E402
from project_version import BUILD, DATA  # noqa: E402

OTHER = ("other", "Other")


def category(path):
    """(id, name) of the README area a file belongs to."""
    return next(((prefix.strip("/").replace("/", "-").lower(), label)
                 for prefix, label in AREAS if path.startswith(prefix)), OTHER)


def tracked_sources():
    """Committed files under src/, by lower-case path: some owner paths differ in case."""
    out = subprocess.check_output(["git", "ls-files", "-z", "src"], cwd=ROOT, text=True)
    return {path.lower(): path for path in out.split("\0") if path}


def demangle(names):
    """C++ names as ByteMatch looks them up, without the inventory's own "@file" suffix."""
    plain = [name.split("@")[0] for name in names]
    out = subprocess.run(["c++filt"], input="\n".join(plain) + "\n", capture_output=True,
                         text=True, check=True).stdout.splitlines()
    if len(out) != len(names):
        raise ValueError("c++filt returned a different number of names")
    return dict(zip(names, out))


def measures(units):
    """objdiff's totals for units, each a list of (size, matched). 64-bit counts are strings, as in objdiff."""
    functions = [f for unit in units for f in unit]
    complete = [unit for unit in units if all(ok for _, ok in unit)]
    linked = sum(s for unit in complete for s, _ in unit)
    total, matched = sum(s for s, _ in functions), sum(s for s, ok in functions if ok)
    count, exact = len(functions), sum(ok for _, ok in functions)
    code = 100 * matched / total if total else 100.0
    return {"fuzzy_match_percent": code, "total_code": str(total), "matched_code": str(matched),
            "matched_code_percent": code, "matched_data_percent": 100.0,
            "total_functions": count, "matched_functions": exact,
            "matched_functions_percent": 100 * exact / count if count else 100.0,
            "complete_code": str(linked), "complete_code_percent": 100 * linked / total if total else 100.0,
            "complete_data_percent": 100.0, "total_units": len(units), "complete_units": len(complete)}


def build(functions, owners, sources, demangled):
    grouped = collections.defaultdict(list)
    for row in functions:
        if row["Quality"] == "L":
            continue
        owner = owners.get(row["Address"]) or "unassigned"
        owner = owner.removeprefix("src/")
        source = sources.get(f"src/{owner}".lower())
        grouped[source.removeprefix("src/") if source else owner, source].append(row)

    units, areas = [], collections.defaultdict(list)
    for (path, source), rows in sorted(grouped.items(), key=lambda item: item[0][0]):
        sizes = [(int(r["Size"]), r["Quality"] == "O") for r in rows]
        area = category(path)
        areas[area].append(sizes)
        metadata = {"complete": all(ok for _, ok in sizes), "progress_categories": [area[0]]}
        if source:  # The protobuf bindings are generated from the game and never committed.
            metadata["source_path"] = source
        units.append({
            "name": str(PurePosixPath(path).with_suffix("")),
            "measures": measures([sizes]),
            "functions": [{
                "name": r["Name"], "size": str(size), "fuzzy_match_percent": 100.0 if ok else 0.0,
                "metadata": {"demangled_name": demangled[r["Name"]],
                             "virtual_address": str(int(r["Address"], 16))},
            } for r, (size, ok) in zip(rows, sizes)],
            "metadata": metadata,
        })
    if len({u["name"] for u in units}) != len(units):
        raise ValueError("Two source files give the same unit name")

    order = [category(prefix) for prefix, _ in AREAS] + [OTHER]
    return {
        "measures": measures([unit for area in areas.values() for unit in area]),
        "units": units,
        "version": 2,
        "categories": [{"id": area[0], "name": area[1],
                        "measures": measures(areas[area])}
                       for area in order if area in areas],
    }


def read(name):
    with open(DATA / name, newline="") as f:
        return list(csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, default=BUILD / "report.json")
    args = parser.parse_args()
    functions = read("functions.csv")
    owners = {r["Address"]: r["File"] for r in read("function_files.csv")}
    report = build(functions, owners, tracked_sources(), demangle([r["Name"] for r in functions]))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    m = report["measures"]
    print(f'{args.output}: {m["matched_functions"]:,} of {m["total_functions"]:,} functions match, '
          f'{len(report["units"]):,} units')


if __name__ == "__main__":
    main()
