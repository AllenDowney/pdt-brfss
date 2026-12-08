"""Build the BRFSS slice's records, 2011-2025, from the codebooks and the SAS transport files.

Usage:
    python build/build_records.py

Reads build/slice.yaml, each year's codebook (data/raw/<year>/, PDF or HTML; the 2022 and
2023 HTML come zipped) and each year's data (data/raw/<year>/LLCP<year>XPT.zip, read with
pdt.xport, only the slice's columns). Writes metadata/releases/<year>/variables.jsonl,
metadata/groups.jsonl (the codebook's sections and modules, per release) and build/report.md.

Where each field comes from:
- label, question text (and prologue), description of a calculated variable, codes and
  value labels, each code's notes (values[].note: how a calculated variable's code is
  derived), section: the codebook
- which codes occur, availability (year, and state for items not asked everywhere), n,
  storage type: the data file
- measure: build/slice.yaml (hand)
- which codes are missing, and why: rule brfss_missing_from_labels (the codebook doesn't
  mark them); variable type: rule brfss_variable_type; storage type: rule
  storage_type_from_values
"""

import collections
import json
import re
import sys
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build"))
from codebook import parse  # noqa: E402
from pdt.data import Code  # noqa: E402
from pdt.xport import read_sas_xport, xport_variables  # noqa: E402

RAW, INTERIM, META = ROOT / "data" / "raw", ROOT / "data" / "interim", ROOT / "metadata"
DATASET = "brfss"
AUTHOR, DATE = "Claude (PublicDataToolkit Task 30)", "2026-11-19"
RULE_VERSION = "0.3"   # 0.2 (2026-11-29): " - Go to" skips and "Don´t"; implied decimals; weights described, not asked
# 0.3 (2026-12-08): implied decimals only from a note about the variable itself; "Not asked" in a
# compound missing label; the "Calculated Variables" section marks a computed variable


# ---------------------------------------------------------------- inputs

def load_slice():
    return yaml.safe_load((ROOT / "build" / "slice.yaml").read_text())


def years(spec):
    first, last = spec["years"]
    return list(range(first, last + 1))


def name_in(concept, year):
    for span, name in concept["names"].items():
        if span == "all":
            return name
        a, _, b = str(span).partition("-")
        if int(a) <= year <= int(b or a):
            return name
    return None


def codebook_path(year):
    """The year's codebook file to parse: a PDF, an HTML file, or the HTML inside the zip."""
    raw = sorted(p for p in (RAW / str(year)).iterdir() if re.search(r"codebook", p.name, re.I))
    if not raw:
        raise FileNotFoundError(f"no codebook for {year}")
    p = raw[0]
    if p.suffix.lower() == ".zip":
        with zipfile.ZipFile(p) as z:
            member = next(n for n in z.namelist() if n.lower().endswith((".html", ".htm")))
            out = INTERIM / str(year) / Path(member).name
            if not out.exists():
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(z.read(member))
        return out
    return p


def data_path(year):
    return next(p for p in (RAW / str(year)).iterdir() if re.search(r"XPT\.zip$", p.name, re.I))


def source_id(year, kind):
    return f"brfss-{year}-{kind}"


# ---------------------------------------------------------------- rules

# Rule brfss_missing_from_labels: the codebook doesn't mark missing codes. A code is missing
# when every part of its label (split at "/" and "or") is one of these; "Not asked or
# Missing" (the BLANK row, SAS's system missing) is not asked, or no answer recorded.
MISSING_PARTS = {"don't know": ["dk"], "not sure": ["dk"], "dk": ["dk"], "ns": ["dk"],
                 "refused": ["refused"], "missing": ["no_answer"], "not asked": ["not_asked"]}


# A skip instruction after the label: "Refused—Go to Section 07.05" (2011-2022) or
# "Refused - Go to Section 13.01 FLUSHOT7" (2023).
SKIP = re.compile(r"(?:\s*(?:—|–|--)\s*|\s+-\s+)(?:go to|if|skip)\b.*$", re.I)


def missing_types(label):
    """Missing types for a label, ignoring a skip instruction ("Refused—Go to Section 07.05")."""
    text = re.sub(r"\s+", " ", SKIP.sub("", label).strip().lower().replace("’", "'").replace("´", "'"))
    if text == "not asked or missing":
        return ["not_asked", "no_answer"]
    parts = [p.strip() for p in re.split(r"/|\bor\b", text) if p.strip()]
    if not parts or any(p not in MISSING_PARTS for p in parts):
        return None
    types = []
    for p in parts:
        types += [t for t in MISSING_PARTS[p] if t not in types]
    return types


# Rule brfss_variable_type: "Calculated variables are identifiable by a preceding underscore"
# (BRFSS Data User Guide, 2013, p. 10), or are in the codebook's "Calculated Variables" section
# (WTKG3, HTM4; from 2026-12-08); design and weight variables by name.
# _STATE is the state's FIPS code, in the codebook's record identification section; CDC's design variables are
# _STSTR, _PSU and _LLCPWT (Task 82: it was typed design before).
DESIGN = {"_STSTR": "design", "_PSU": "design", "_STATE": "administrative", "_LLCPWT": "weight",
          "IYEAR": "administrative"}
# Rule brfss_role: the record's role (STANDARD §4.1) from its variable type.
ROLE_OF_TYPE = {"design": "design", "weight": "weight", "administrative": "administrative", "computed": "recode",
                "response": "answer"}


def variable_type(name, entry=None):
    """CDC's intermediate variables (WTKG3, HTM4) have no underscore but are in the codebook's
    "Calculated Variables" section ("Most - but not all - of the intermediate variables end with an
    underscore", the calculated-variables documents): that section marks them too."""
    if name in DESIGN:
        return DESIGN[name]
    if name.startswith("_") or (entry and (entry.get("section") or "").lower().startswith("calculated variables")):
        return "computed"
    return "response"


def code_of(text, as_text=False):
    """A codebook value as the data stores it: 1, 2.5, or "." for BLANK; text for a string variable."""
    if text == "BLANK":
        return "."
    if as_text:
        return text
    return float(text) if "." in text else int(text)


RANGE = re.compile(r"^(-?[\d.]+)\s*-\s*(-?[\d.]+)$")
SUSPECT = re.compile(r"^(?:BLANK|HIDDEN)\b|^\d[\d,]*\s{2,}|\s{3,}|\s\d{1,3}(?:,\d{3})+\s+[\d.]+\s|Notes:|\xad|Overall version|Codebook Report|weighted with _")


def question_number(entry):
    """The questionnaire's number: "1.1" (2011-2015 print section.question as the section number),
    else section (or module) and question number."""
    sec = entry.get("section_number") or entry.get("module_number")
    q = entry.get("question_number")
    if sec and q:
        return f"{sec}.{q}" if not entry.get("module_number") else f"M{sec}.{q}"
    return str(sec) if sec and "." in str(sec) else None


def is_module(entry):
    sec = (entry.get("section") or "") + " " + str(entry.get("module_number") or "")
    return bool(entry.get("module_number")) or bool(re.search(r"module", sec, re.I))


# ---------------------------------------------------------------- data

def read_year(year, names):
    cols = list(dict.fromkeys(["_STATE"] + names))
    labels = {v["name"].upper(): v["label"] for v in xport_variables(data_path(year))}
    return read_sas_xport(data_path(year), cols), {c: labels.get(c.upper()) for c in cols}


def key(v):
    """A cell as the codebook writes codes: 1 (not 1.0), 2.5, '.' for SAS's missing."""
    if isinstance(v, Code):
        return str(v)
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


# ---------------------------------------------------------------- build

def build_variable(year, name, concept, entry, frame, data_label):
    cb_source, data_source = source_id(year, "codebook"), source_id(year, "data")
    rec = {"dataset": DATASET, "release": str(year), "name": name}
    fields = {}
    if entry and entry.get("label"):
        rec["label"] = entry["label"]
    elif data_label:
        rec["label"] = data_label
        fields["label"] = {"origin": "data_file", "source": data_source}
    vtype = variable_type(name, entry)
    if entry and entry.get("question"):
        if vtype in ("computed", "design", "weight", "administrative"):
            # Calculated, design and weight variables: the codebook's "Question" field describes the
            # variable; nobody was asked it.
            rec["description"] = entry["question"]
        else:
            q = {"text": entry["question"]}
            if entry.get("prologue"):
                q = {"text": f"{entry['prologue']} {entry['question']}", "stem": entry["prologue"],
                     "item": entry["question"]}
            number = question_number(entry)
            if number:
                q["number"] = number
            rec["questions"] = [q]
    col = frame[name]
    is_text = any(isinstance(v, str) and not isinstance(v, Code) for v in col)
    seen = collections.Counter(key(v) for v in col)
    values, ranges, hidden_note = [], [], None
    rows = entry["rows"] if entry else []
    # A year's facts the codebook prints wrongly, by hand (build/slice.yaml `hand`): 2011's HTM4
    # table is one unlabeled row "91", the bottom of the range later codebooks print as "91 - 244".
    hand = (concept.get("hand") or {}).get(year) or {}
    if hand.get("range"):
        lo, hi = hand["range"]
        rows = [r for r in rows if not (r["value"] == str(lo) and not r["label"])]
        ranges.append((lo, hi, f"{lo} - {hi}", None, None))
    for row in rows:
        v = row["value"]
        note = " ".join(row["notes"])   # the codebook's "Notes:" under a code, verbatim
        m = RANGE.match(v)
        if m:
            ranges.append((code_of(m.group(1)), code_of(m.group(2)), v, row["label"], note))
            continue
        if v == "HIDDEN":       # "Data not displayed": the codebook hides the distribution (strata, weights)
            hidden_note = f"The codebook doesn't print this variable's values: \"{row['label']}\"."
            continue
        if v == "BLANK" and not row["label"]:
            # _RACEGR2 2011-12: a BLANK row with a count and no label. The percentages leave it
            # out, but the codebook doesn't say what it is, so it stays unresolved (STANDARD.md §4.2).
            values.append({"code": ".", "kind": "unresolved",
                           **({"note": note} if note else {}),
                           "origin": {"origin": "publisher", "source": cb_source,
                                      "note": (f"The {year} codebook lists BLANK with frequency "
                                               f"{row['frequency']:,} and no label or percentages. "
                                               "Checked the codebook entry and the variable's notes; "
                                               "neither says what it means.")}})
            continue
        types = missing_types(row["label"]) if row["label"] else None
        val = {"code": code_of(v, is_text), "kind": "missing" if types else "valid"}
        if row["label"]:
            val["label"] = row["label"]
        if note:
            val["note"] = note
        if types:
            val["missing_types"] = types
        values.append(val)
    documented = {v["code"] for v in values}
    # One range is valid_range. Several with different meanings (ALCDAY5: 101-107 days per
    # week, 201-230 days in the past 30) are a list, each with the codebook's label (STANDARD.md §4.1).
    rng = None
    if len(ranges) == 1:
        lo, hi, text, label, note = ranges[0]
        rng = {"min": lo, "max": hi, "note": f"The codebook's row '{text}' ({label})." + (f" Notes: {note}" if note else "")}
    elif ranges:
        rng = [{"min": lo, "max": hi, "label": label, **({"note": note} if note else {})}
               for lo, hi, _, label, note in ranges]

    def in_range(c):
        return isinstance(c, (int, float)) and any(lo <= c <= hi for lo, hi, *_ in ranges)
    # Codes in the data that the codebook doesn't list: whole numbers outside the documented
    # range, and SAS missing values. Non-integer values belong to a range (BMI, weights).
    hidden = any(r["value"] == "HIDDEN" for r in (entry["rows"] if entry else []))
    undocumented = {} if hidden else {
        c: n for c, n in seen.items() if c not in documented and not in_range(c) and not isinstance(c, float)}
    for c, n in sorted(undocumented.items(), key=lambda kv: str(kv[0])):
        values.append({"code": c, "kind": "unresolved",
                       "origin": {"origin": "data_file", "source": data_source,
                                  "note": f"Occurs {n:,} times in the data; not in the {year} codebook."}})
    if values:
        rec["values"] = values
    if rng:
        rec["valid_range"] = rng
    # The codebook's notes say when a number is stored without its decimal point: _BMI5
    # "WTKG3/(HTM4*HTM4) (Has 2 implied decimal places)", stored 2345 for 23.45.
    # Only a note about this variable: _BMI5CAT's rows say "(_BMI5 has 2 implied decimal
    # places)", which is about _BMI5, not the category codes (pdt-brfss #1).
    notes_text = json.dumps(rng or "") + " " + " ".join(
        row.get("label", "") + " " + " ".join(row["notes"]) for row in (entry["rows"] if entry else []))
    implied = None
    # "Has 2 implied decimal places" (_BMI5) or "[2 implied decimal places]" (WTKG3, HTM4).
    for m in re.finditer(r"(?:\b([A-Z_][A-Z0-9_]*)\s+)?(?:has\s+|\[)(\d) implied decimal", notes_text, re.I):
        subject = m.group(1)
        if subject is None or subject.upper() == name.upper() or not re.search(r"[0-9_]|^[A-Z]+$", subject):
            implied = m
            break
    if implied:
        rec["implied_decimals"] = int(implied.group(2))
        fields["implied_decimals"] = {"origin": "publisher", "source": cb_source,
                                      "note": f"The codebook's note: \"Has {implied.group(2)} implied decimal places\"."
                                      if "[" not in implied.group(0) else
                                      f"The codebook's value label: \"[{implied.group(2)} implied decimal places]\"."}
    if hand:
        # build/slice.yaml `hand`: what the codebook prints wrongly for this year, and the evidence.
        by_hand = {"origin": "hand", "author": "Claude (PublicDataToolkit Task 94)", "date": hand["date"],
                   "source": cb_source, "note": " ".join(hand["note"].split())}
        if hand.get("range"):
            lo, hi = hand["range"]
            rec["valid_range"] = {"min": lo, "max": hi, "note": f"By hand: {lo} - {hi}; see the field's provenance."}
            fields["valid_range"] = by_hand
        if hand.get("implied_decimals"):
            rec["implied_decimals"] = hand["implied_decimals"]
            fields["implied_decimals"] = by_hand
    nums = [v for v in col if isinstance(v, float)]
    if is_text:
        rec["storage_type"] = "string"
    elif nums:
        rec["storage_type"] = "integer" if all(x.is_integer() for x in nums) else "float"
    if concept.get("measure"):
        rec["measure"] = concept["measure"]
    if concept.get("description") and not rec.get("description"):
        rec["description"] = concept["description"]
        fields["description"] = {"origin": "hand", "author": "Claude (PublicDataToolkit Task 81)", "date": "2026-11-29",
                                 "note": "How to read the codes, from the codebook's codes and valid range."}
    if concept.get("hand_description"):
        # build/slice.yaml `hand_description`: what the codebook's description leaves out (pdt-brfss #6).
        hd = concept["hand_description"]
        replaced = rec.get("description")
        rec["description"] = " ".join(hd["text"].split())
        fields["description"] = {
            "origin": "hand", "author": "Claude (PublicDataToolkit Task 94)", "date": hd["date"],
            "source": source_id(year, hd["sources"][0]),
            "note": " ".join(hd["note"].split())
                    + (f" It replaces the codebook's description, \"{replaced}\"." if replaced else "")}
    rec["variable_type"] = vtype
    rec["role"] = ROLE_OF_TYPE[vtype]
    # availability: the year, or the year by state when the item is in a module some states skipped
    not_valid = {v["code"] for v in values if v["kind"] != "valid"}
    valid = col.map(lambda x: key(x) not in not_valid and not isinstance(x, Code))
    asked = col.map(lambda x: not (isinstance(x, Code) and str(x) == "."))
    states = frame["_STATE"].map(key)
    all_states, asked_states = set(states), set(states[asked])
    if not valid.any():
        rec["availability"] = []         # in the file and the codebook, but no state asked it
    elif entry and is_module(entry) and asked_states != all_states:
        by_state = collections.Counter(states[valid])
        rec["availability"] = [{"wave": str(year), "geography": str(s), "n": int(by_state.get(s, 0))}
                               for s in sorted(asked_states)]
    else:
        rec["availability"] = [{"wave": str(year), "n": int(valid.sum())}]
    if hidden_note:
        rec["notes"] = hidden_note
    loc = {"source": cb_source, "anchor": name}
    if entry and entry.get("page"):
        loc["page"] = entry["page"]
    rec["source_location"] = loc
    fields.update({
        "values": {"origin": "publisher", "source": cb_source,
                   "note": "Codes, labels and each code's notes from the codebook's value table; "
                           "which are missing by rule."},
        "availability": {"origin": "data_file", "source": data_source,
                         "note": "Counted in the data: the number of values that aren't a missing-value code. "
                                 "For an item in an optional module, which only some states asked, the count "
                                 "is given for each state that asked it, by its FIPS code (_STATE)."},
        "storage_type": {"origin": "rule", "rule": "storage_type_from_values", "rule_version": RULE_VERSION,
                         "source": data_source},
        "variable_type": {"origin": "rule", "rule": "brfss_variable_type", "rule_version": RULE_VERSION},
        "role": {"origin": "rule", "rule": "brfss_role", "rule_version": RULE_VERSION,
                 "note": "From the variable type: design, weight and administrative as named; a calculated variable "
                         "(a leading underscore) is a recode; a questionnaire item is an answer."},
    })
    if concept.get("measure"):
        fields["measure"] = {"origin": "hand", "author": AUTHOR, "date": DATE,
                             "note": "The kind of quantity the valid values are, chosen when the slice was defined "
                                     "(build/slice.yaml), from the codebook's codes and ranges."}
        if concept.get("measure_judgment"):
            j = concept["measure_judgment"]
            fields["measure"] = {"origin": "hand", "author": "Claude (PublicDataToolkit Task 81)",
                                 "date": j["date"], "note": " ".join(j["note"].split())}
    if entry and entry.get("repaired_fffd"):
        # build/codebook.py, repair_fffd: CDC's 2024 codebook prints U+FFFD for an apostrophe or a dash.
        fields["values"]["note"] += (
            f" The {year} codebook prints the replacement character U+FFFD where an apostrophe or a dash was "
            "(\"Don�t know\", \"Refused�Go to Section\"); the build reads it as an apostrophe in a "
            "contraction and as a dash before \"Go to\" or \"Code=\", the forms earlier codebooks print. CDC's "
            "text, as printed: " + "; ".join(f"\"{c}\"" for c in entry["repaired_fffd"][:3])
            + (" ..." if len(entry["repaired_fffd"]) > 3 else "") + ".")
    rec["provenance"] = {
        "record": ({"origin": "publisher", "source": cb_source} if entry else
                   {"origin": "data_file", "source": data_source,
                    "note": f"Not in the {year} codebook; label from the data file."}),
        "fields": fields,
        "codes": {"origin": "rule", "rule": "brfss_missing_from_labels", "rule_version": RULE_VERSION,
                  "source": cb_source},
    }
    if entry:
        ext = {k: str(entry[k]) for k in ("section", "module_number") if entry.get(k)}
        if ext:
            rec["extensions"] = {"brfss": ext}
    return rec, undocumented


def section_groups(year, entries, names):
    groups = {}
    for n in names:
        e = entries.get(n.upper())
        if not e or not e.get("section"):
            continue
        sec = e["section"]
        num = e.get("module_number") or e.get("section_number") or ""
        kind = "module" if is_module(e) else "section"
        gid = f"{year}-{kind}-" + re.sub(r"[^a-z0-9]+", "-", sec.lower()).strip("-")
        g = groups.setdefault(gid, {"id": gid, "kind": kind, "label": f"{sec} ({year})",
                                    "members": [], "ordered": False,
                                    "origin": {"origin": "publisher", "source": source_id(year, "codebook"),
                                               "note": f"The {year} codebook's section"
                                                       + (f" {num}" if num else "") + "."}})
        g["members"].append({"release": str(year), "name": n})
    return list(groups.values())


def main():
    spec = load_slice()
    report = [f"# Build report: BRFSS slice, {spec['years'][0]}-{spec['years'][1]}", "",
              "Generated by `build/build_records.py`. Do not edit.", ""]
    all_groups, summary, look = [], [], []
    missing_by_type = collections.Counter()
    for year in years(spec):
        names = {c: name_in(concept, year) for c, concept in spec["concepts"].items()}
        names = {c: n for c, n in names.items() if n}
        entries = parse(codebook_path(year), cache_dir=INTERIM / str(year))
        frame, data_labels = read_year(year, list(names.values()))
        records = []
        for concept_id, name in names.items():
            entry = entries.get(name.upper())
            if not entry:
                look.append(f"- {year} `{name}`: not in the codebook")
            rec, undocumented = build_variable(year, name, spec["concepts"][concept_id], entry, frame,
                                               data_labels.get(name))
            for c, n in undocumented.items():
                look.append(f"- {year} `{name}` code {c!r}: occurs {n:,} times, not in the codebook; unresolved")
            for v in rec.get("values", []):
                for t in v.get("missing_types", []):
                    missing_by_type[t] += 1
            # A label that looks like a table row, a count or a stray fragment means the parser
            # took the wrong line (as it did for _LLCPWT 2011-2015 before running headers were
            # matched as whole lines).
            for where, text in [("label", rec.get("label"))] + [
                    (f"code {v['code']!r} label", v.get("label")) for v in rec.get("values", [])]:
                if text and (SUSPECT.search(text) or text[:1].islower()):
                    look.append(f"- {year} `{name}` {where} looks wrong: {text[:80]!r}")
            records.append(rec)
        write_jsonl(META / "releases" / str(year) / "variables.jsonl", records)
        all_groups += section_groups(year, entries, list(names.values()))
        by_state = [r["name"] for r in records if any("geography" in a for a in r["availability"])]
        summary.append(f"| {year} | {len(entries)} | {len(records)} | {len(frame):,} | "
                       f"{len(set(frame['_STATE']))} | {', '.join(by_state) or '-'} |")
        print(year, len(records), "records,", len(frame), "rows", file=sys.stderr)
    write_jsonl(META / "groups.jsonl", all_groups)
    report += ["| Year | Codebook entries | Records | Rows | States | By state (not asked everywhere) |",
               "|---|---|---|---|---|---|"] + summary
    report += ["", "## Missing types assigned (brfss_missing_from_labels), by number of codes", "",
               "| Type | Codes |", "|---|---|"] + [f"| `{t}` | {n} |" for t, n in sorted(missing_by_type.items())]
    report += ["", "## Values and labels to look at", ""] + (look or ["None."])
    (ROOT / "build" / "report.md").write_text("\n".join(report) + "\n")


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
