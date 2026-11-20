#!/usr/bin/env python3
"""Write the BRFSS releases in the common format (STANDARD.md §8).

Reads each year's SAS transport file straight from the CDC's zip in data/raw (fetch them with
scripts/download.py), only the columns this repo has records for, with build/xport.py, which
keeps SAS's missing values: "." becomes the code "." ("Not asked or Missing"). Writes
data/processed/brfss-<year>.parquet, then reads each back and compares every cell with the
publisher's file, so the conversion is lossless.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "build"))

try:
    from pdt.release import data_source, write_release
    from xport import read_xport
except ImportError:
    sys.exit("Needs the PublicDataToolkit library: pip install -e ../PublicDataToolkit, "
             "or run through `make data`.")


def read(release, table, names):
    source = data_source(ROOT, release, table, format="sas-xpt")
    path = ROOT / source["path"]
    if not path.exists():
        sys.exit(f"{path} is missing; run scripts/download.py first")
    frame, _ = read_xport(path, names)
    return frame, source["id"]


if __name__ == "__main__":
    write_release(ROOT, read)
