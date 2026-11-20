"""Write metadata/annotations/series.jsonl: concepts followed across BRFSS years (STANDARD.md §6).

Usage:
    python build/build_series.py      (after build_records.py)

A series groups one variable per release into a concept a reader follows over time, across
renames that CDC doesn't state, so no link connects them (rule 2). The grouping is ours, made
by hand from build/slice.yaml's names by year, not the publisher's, and results built on it
are `approximate`. Two series for now, the renames a reader is most likely to need:
- depression: ADDEPEV2 (2011-2018), ADDEPEV3 (2019-2023); the question was reworded in 2017
  and the variable renamed in 2019.
- sex: SEX (2011-2017), SEX1 (2018), SEXVAR (2019-2023).
"""

import json

from build_records import META, load_slice, name_in, years

AUTHOR, DATE = "Claude (PublicDataToolkit Task 67)", "2026-11-20"
SERIES = {
    "depression": ("depression_diagnosis",
                   "Depressive disorder diagnosis, 2011-2023: ADDEPEV2 to 2018, ADDEPEV3 from "
                   "2019. CDC states no rename between them; the question's wording changed in 2017 "
                   "(build/links_report.md)."),
    "sex": ("sex",
            "Respondent's sex, 2011-2023: SEX to 2017, SEX1 in 2018, SEXVAR from 2019. CDC states no "
            "rename between them; compare each year's record before pooling."),
}


def main():
    spec = load_slice()
    lines = []
    for concept, (series_id, note) in SERIES.items():
        for year in years(spec):
            name = name_in(spec["concepts"][concept], year)
            if not name:
                continue
            lines.append({"target": {"variable": name, "release": str(year)}, "kind": "series",
                          "value": series_id,
                          "origin": {"origin": "hand", "author": AUTHOR, "date": DATE,
                                     "note": note + " Grouped by hand from build/slice.yaml; ours, not CDC's."}})
    out = META / "annotations" / "series.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        for line in lines:
            f.write(json.dumps(line) + "\n")
    print(f"{len(lines)} series annotations")


if __name__ == "__main__":
    main()
