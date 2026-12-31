#!/usr/bin/env python3
"""List the New York source files. Download only when --yes is given."""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NYC = ROOT / "data" / "nyc"
RAW = ROOT / "data" / "raw"

LIMIT = "500000"

FILES = [
    {
        "name": "gtfs_subway.zip",
        "dest": NYC / "gtfs_subway.zip",
        "url": "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip",
        "source": "MTA static timetable",
        "licence": "MTA open data terms",
    },
    {
        "name": "stations.csv",
        "dest": NYC / "stations.csv",
        "url": f"https://data.ny.gov/resource/39hk-dx4f.csv?$limit={LIMIT}",
        "source": "data.ny.gov 39hk-dx4f",
        "licence": "MTA open data terms",
    },
    {
        "name": "assets.csv",
        "dest": NYC / "assets.csv",
        "url": f"https://data.ny.gov/resource/94fv-bak7.csv?$limit={LIMIT}",
        "source": "data.ny.gov 94fv-bak7",
        "licence": "MTA open data terms",
    },
    {
        "name": "od.csv",
        "dest": NYC / "od.csv",
        "url": (
            "https://data.ny.gov/resource/28vm-gjqr.csv"
            f"?$limit={LIMIT}"
            "&$select=origin_station_complex_id,destination_station_complex_id,hour_of_day,estimated_average_ridership"
            "&$where=month=10 AND day_of_week='Wednesday' AND hour_of_day=8"
        ),
        "source": "data.ny.gov 28vm-gjqr, one weekday and hour",
        "licence": "MTA open data terms",
    },
    {
        "name": "availability.csv",
        "dest": NYC / "availability.csv",
        "url": f"https://data.ny.gov/resource/rc78-7x78.csv?$limit={LIMIT}",
        "source": "data.ny.gov rc78-7x78",
        "licence": "MTA open data terms",
    },
    {
        "name": "paths.csv",
        "dest": NYC / "paths.csv",
        "url": "https://raw.githubusercontent.com/tsdataclinic/mta/master/data/processed/stationgraph/edgelist_w_pid.csv",
        "source": "Data Clinic station graphs, 2021",
        "licence": "Apache-2.0",
    },
    {
        "name": "outages-2026-10.parquet",
        "dest": RAW / "outages-2026-10.parquet",
        "url": "https://data.transitlab.nyc/v1/elevator_outages/year=2026/month=10/2026-10.parquet",
        "source": "Transit Lab elevator_outages, October 2026",
        "licence": "CC BY 4.0",
    },
    {
        "name": "outages-2026-11.parquet",
        "dest": RAW / "outages-2026-11.parquet",
        "url": "https://data.transitlab.nyc/v1/elevator_outages/year=2026/month=11/2026-11.parquet",
        "source": "Transit Lab elevator_outages, November 2026",
        "licence": "CC BY 4.0",
    },
    {
        "name": "outages-2026-12.parquet",
        "dest": RAW / "outages-2026-12.parquet",
        "url": "https://data.transitlab.nyc/v1/elevator_outages/year=2026/month=12/2026-12.parquet",
        "source": "Transit Lab elevator_outages, December 2026",
        "licence": "CC BY 4.0",
    },
]


def _size(path: Path) -> str:
    if path.is_file():
        n = path.stat().st_size
        if n >= 1_000_000:
            return f"{n / 1_000_000:.1f} MB on disk"
        if n >= 1000:
            return f"{n / 1000:.1f} kB on disk"
        return f"{n} bytes on disk"
    return "not downloaded"


def list_files() -> None:
    print("AccessWorks New York files. Nothing is downloaded unless you pass --yes.")
    print()
    for item in FILES:
        print(item["name"])
        print(f"  source:  {item['source']}")
        print(f"  url:     {item['url']}")
        print(f"  licence: {item['licence']}")
        print(f"  size:    {_size(item['dest'])}")
        print(f"  save as: {item['dest'].relative_to(ROOT)}")
        print()
    print("After the parquet files are in data/raw/, convert them with:")
    print("  python3 tools/parquet_to_csv.py data/raw/outages-2026-10.parquet data/raw/outages-2026-11.parquet data/raw/outages-2026-12.parquet data/nyc/outages.csv")


def download() -> None:
    NYC.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)
    for item in FILES:
        dest = item["dest"]
        print(f"downloading {item['name']} ...")
        urllib.request.urlretrieve(item["url"], dest)
        print(f"  wrote {dest} ({dest.stat().st_size} bytes)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="List or download New York source files.")
    parser.add_argument("--yes", action="store_true", help="download every file")
    args = parser.parse_args(argv)
    if args.yes:
        download()
    else:
        list_files()
    return 0


if __name__ == "__main__":
    sys.exit(main())
