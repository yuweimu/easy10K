#!/usr/bin/env python3
"""Find repeated line-item IDs and names across the item chart files."""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path


DEFAULT_FILES = (
    Path(__file__).with_name("line-item-chart.txt"),
    Path(__file__).with_name("item-charts") / "banking.txt",
    Path(__file__).with_name("item-charts") / "insurance.txt",
)


def read_items(paths: list[Path]) -> list[tuple[str, str, Path, int]]:
    items = []
    for path in paths:
        with path.open(encoding="utf-8") as source:
            for line_number, raw_line in enumerate(source, 1):
                content = raw_line.partition("#")[0].strip()
                if not content:
                    continue
                fields = [field.strip() for field in content.split("|", 1)]
                if len(fields) != 2 or not all(fields):
                    print(f"Skipping malformed line {path}:{line_number}: {raw_line.rstrip()}")
                    continue
                item_id, name = fields
                items.append((item_id, name, path, line_number))
    return items


def report_duplicates(
    items: list[tuple[str, str, Path, int]], key_index: int, label: str,
    *, verbose: bool = False,
) -> int:
    grouped: dict[str, list[tuple[str, str, Path, int]]] = defaultdict(list)
    for item in items:
        grouped[item[key_index]].append(item)
    duplicates = [(key, rows) for key, rows in grouped.items() if len(rows) > 1]
    conflicts = [(key, rows) for key, rows in duplicates
                 if len({item[1 - key_index] for item in rows}) > 1]
    print(f"{label}: {len(duplicates)} repeated values; {len(conflicts)} map to different counterparts")
    if not conflicts:
        print("  None")
    for key, rows in sorted(conflicts, key=lambda entry: (len(entry[1]), entry[0])):
        opposite_values = {item[1 - key_index] for item in rows}
        source_files = {item[2] for item in rows}
        note = (f" ({len(rows)} entries from {len(source_files)} files, "
                f"{len(opposite_values)} distinct counterparts)")
        line = f"  {key}{note}"
        if (len(rows) > len(source_files)
                or len(opposite_values) > len(source_files)):
            line = f"\033[91m{line}\033[0m"
        print(line)
        if verbose:
            for item_id, name, path, line_number in rows:
                print(f"    {path}:{line_number}: {item_id}|{name}")
    return len(duplicates)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, default=DEFAULT_FILES,
                        help="chart files (defaults to the three project charts)")
    parser.add_argument("--verbose", action="store_true",
                        help="show locations for every repeated value")
    args = parser.parse_args()
    missing = [path for path in args.files if not path.is_file()]
    if missing:
        parser.error("file(s) not found: " + ", ".join(map(str, missing)))

    items = read_items(args.files)
    print("Files checked:")
    for path in args.files:
        print(f"  {path}")
    print()
    # ID 0 is an explicit ignore marker shared by many unrelated labels, not
    # a semantic line-item ID, so it is excluded from duplicate-ID results.
    id_items = [item for item in items if item[0] != "0"]
    id_count = report_duplicates(id_items, 0, "Duplicate item IDs", verbose=args.verbose)
    print()
    name_count = report_duplicates(items, 1, "Duplicate item names", verbose=args.verbose)
    return 1 if id_count or name_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
