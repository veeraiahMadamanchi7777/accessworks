#!/usr/bin/env python3
"""Convert Transit Lab elevator outage parquet files to outages.csv."""

from __future__ import annotations

import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

NEEDED = ["observed_at", "event", "equipment", "equipment_type", "ada", "is_upcoming", "outage_start"]


def _die(message: str, code: int = 2) -> None:
    sys.stderr.write(message.rstrip() + "\n")
    raise SystemExit(code)


def _fmt_time(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _fmt_bool(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return "true"
    if text in {"false", "0", "no", ""}:
        return "false"
    return text


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        import pyarrow.parquet as pq
    except ImportError:
        _die("pyarrow is missing. This converter needs pyarrow; the rest of AccessWorks does not. Convert the parquet files on a machine that already has pyarrow.")
    if len(argv) < 2:
        _die("usage: python3 tools/parquet_to_csv.py INPUT.parquet [INPUT.parquet ...] OUTPUT.csv")

    inputs = [Path(p) for p in argv[:-1]]
    output = Path(argv[-1])
    rows = []
    for path in inputs:
        if not path.is_file():
            _die(f"cannot read {path}")
        table = pq.read_table(path)
        names = set(table.column_names)
        missing = [c for c in NEEDED if c not in names]
        if missing:
            _die(f"{path} is missing columns: {', '.join(missing)}")
        data = table.select(NEEDED).to_pydict()
        n = table.num_rows
        for i in range(n):
            rows.append(
                {
                    "observed_at": _fmt_time(data["observed_at"][i]),
                    "event": "" if data["event"][i] is None else str(data["event"][i]),
                    "equipment": "" if data["equipment"][i] is None else str(data["equipment"][i]),
                    "equipment_type": "" if data["equipment_type"][i] is None else str(data["equipment_type"][i]),
                    "ada": _fmt_bool(data["ada"][i]),
                    "is_upcoming": _fmt_bool(data["is_upcoming"][i]),
                    "outage_start": "" if data["outage_start"][i] is None else str(data["outage_start"][i]),
                }
            )
    rows.sort(key=lambda r: r["observed_at"])
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=NEEDED)
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} rows to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
