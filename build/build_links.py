"""Build metadata/links.jsonl for the BRFSS slice: continuity across years and derivations.

Usage:
    python build/build_links.py      (after build/build_records.py)

Three kinds of link (STANDARD.md §5.2), each written only when both ends have records:

1. Renames the publisher states. Each year's "Calculated Variables in Data Files" lists
   "X changed to Y due to A changing to B": X (previous year) -> Y (this year), and A -> B.
   origin publisher, with the page. Relations: renamed, plus codes_changed, labels_changed
   or wording_changed where the two years' records differ (rule brfss_compare_records 0.1).
2. The same name in the next release that has it, with identical documentation: label,
   question text or description, codes with labels and kinds, and valid range. same_item,
   origin rule brfss_identical_documentation 0.1. A same-name pair whose documentation
   differs gets no link; it's listed in build/links_report.md with what differs. When codes were
   only added or removed and every shared code is unchanged, the link is codes_extended (rule
   brfss_codes_extended): _STATE's states, IYEAR's years.
3. derived_from, within a release: a calculated variable -> each variable its codebook notes
   name ("Notes: SMOKE100 = 1 and SMOKEDAY = 1"). origin publisher (the codebook), the names
   taken from the notes by rule brfss_notes_inputs 0.1. NAME_FIXES maps names the notes print
   that aren't in the data.

4. Links by judgment (origin hand), from build/links_hand.yaml, each quoting both years'
   documentation: pairs the rules leave unlinked. A pair there replaces the same-name rule.

Renames CDC doesn't state (SEX -> SEX1 -> SEXVAR, ADDEPEV2 -> ADDEPEV3, _RACEGR4 -> _RACEGR3)
get no link unless build/links_hand.yaml judges them; build/links_report.md lists them.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from pdt.ranges import valid_ranges

ROOT = Path(__file__).resolve().parents[1]
META, RAW = ROOT / "metadata", ROOT / "data" / "raw"
RULE_VERSION = "0.4"   # 0.2 (2026-11-29): the 2023 " - Go to" skips and "\u00b4" compare as the earlier forms
# 0.3 (2026-12-08): quote marks, apostrophes, accents and U+FFFD aren't compared (INCOME3 2023-2025)
# 0.4 (2026-12-08): codes only added or removed, each shared code unchanged: codes_extended (PublicDataToolkit v0.6.0)

# Names printed in the codebook's notes that aren't variables in the data (origin: hand).
NAME_FIXES = {
    "SMOKEDAY": {"name": "SMOKDAY2",
                 "note": "The _SMOKER3 notes print SMOKEDAY in every year 2011-2023; no year's data has "
                         "SMOKEDAY, and SMOKDAY2 is 'Do you now smoke cigarettes every day, some days, or "
                         "not at all?', whose codes 1-3 and 9 the notes use (origin hand: Claude (PublicDataToolkit Task 30), 2026-11-19)."},
}

RENAME = re.compile(r"(\S+?)\s+(?:was\s+)?changed\s+to\s+(\S+?)[\s.,;]+(?:due\s+to|because)\s+(.+?)(?=\s+\S+\s+(?:was\s+)?changed\s+to\s|$)", re.S)
CHANGING = re.compile(r"(\S+?)\s+changing\s+(?:back\s+)?to\s+(\S+?)[\s.,;]")


def load_records():
    recs = {}
    for path in sorted((META / "releases").glob("*/variables.jsonl")):
        for line in path.read_text().splitlines():
            r = json.loads(line)
            recs[(r["release"], r["name"])] = r
    return recs


def calculated_pages(year):
    """[(page, text)] of the year's calculated-variables PDF."""
    pdf = next(p for p in (RAW / str(year)).iterdir() if re.search(r"calculated", p.name, re.I))
    text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True,
                          text=True).stdout
    return [(i + 1, re.sub(r"\s+", " ", page)) for i, page in enumerate(text.split("\f"))]


def stated_renames(year):
    """[(old, new, page, sentence)] the year's calculated-variables document states."""
    out = []
    for page, text in calculated_pages(year):
        for m in RENAME.finditer(text):
            sentence = m.group(0).strip()
            old, new = m.group(1).strip(".,"), m.group(2).strip(".,")
            out.append((old, new, page, sentence))
            for a, b in CHANGING.findall(m.group(3) + " "):
                out.append((a.strip(".,"), b.strip(".,"), page, sentence))
    return out


# A skip instruction: "Refused\u2014Go to Section 07.05" (2011-2022), "Refused - Go to Section 13.01" (2023).
SKIP = re.compile(r"(?:\s*(?:\u2014|\u2013|--)\s*|\s+-\s+)(?:go to|if|skip)\b.*$", re.I)


# Characters CDC's codebooks print inconsistently for quote marks and apostrophes: straight and
# curly quotes, the acute accent ("Don\u00b4t", "code \u00b4Refused. \u00b4"), and the replacement
# character U+FFFD where the 2024 codebook lost them ("code \ufffdRefused.\ufffd").
QUOTES = re.compile("[\"'\u00b4\u2018\u2019\u201c\u201d\ufffd`]")


def norm(text):
    """Text as brfss_identical_documentation compares it: without quote marks, apostrophes, accents
    or U+FFFD, with spaces collapsed and none before closing punctuation."""
    if text is None:
        return None
    text = re.sub(r"\s+", " ", QUOTES.sub("", text)).strip()
    return re.sub(r"\s+([).,;:?!])", r"\1", text)


def plain(label):
    """A value label without its skip instruction, compared as norm() does."""
    return norm(SKIP.sub("", label or ""))


def documentation(r):
    """What brfss_identical_documentation compares. Not compared, because they're layout rather
    than the item: skip instructions in value labels ("Refused\u2014Go to Section 07.05"), whose
    section numbers move every year, and the acute accent CDC's codebooks print for an apostrophe
    until 2022 ("Don\u00b4t"); and the BLANK row ("Not asked or Missing", code "."), which
    the codebook prints only in years when it occurs."""
    return {
        "label": norm(r.get("label")),
        "text": [norm(q.get("text")) for q in r.get("questions", [])] or norm(r.get("description")),
        "values": [(v["code"], plain(v.get("label")), v["kind"], tuple(v.get("missing_types", [])))
                   for v in r.get("values", []) if v["kind"] != "unresolved" and v["code"] != "."],
        "range": [(x.get("min"), x.get("max"), x.get("label")) for x in valid_ranges(r)],
    }


def extended(da, db):
    """Rule brfss_codes_extended: the same label, text and range, codes only added or removed, and
    every code in both releases with the same label and kind (a state missing from _STATE one year,
    the next year in IYEAR). A code label that only repeats the variable's label counts as none
    (2012-2015 IYEAR: "2012 Interview Year", then "2013" unlabeled). Something in common, a code
    or the valid range, so a release with neither (LSATISFY 2012) isn't joined."""
    if da["text"] != db["text"] or da["label"] != db["label"] or da["range"] != db["range"]:
        return False
    va, vb = ({v[0]: ("" if v[1] == d["label"] else v[1], *v[2:]) for v in d["values"]} for d in (da, db))
    shared = va.keys() & vb.keys()
    return (bool(shared) or bool(da["range"])) and va.keys() != vb.keys() and all(va[c] == vb[c] for c in shared)


def differences(a, b):
    da, db = documentation(a), documentation(b)
    if extended(da, db):
        return ["codes_extended"]
    rel = []
    if da["text"] != db["text"]:
        rel.append("wording_changed")
    codes_a = {(v[0], v[2]) for v in da["values"]}
    codes_b = {(v[0], v[2]) for v in db["values"]}
    if codes_a != codes_b or da["range"] != db["range"]:
        rel.append("codes_changed")
    elif da["values"] != db["values"] or da["label"] != db["label"]:
        rel.append("labels_changed")
    return rel


def main():
    recs = load_records()
    releases = sorted({r for r, _ in recs}, key=int)
    links, report, unlinked = [], [], []
    renamed_pairs = set()

    # 1. renames the publisher states
    for year in releases:
        prev = str(int(year) - 1)
        for old, new, page, sentence in stated_renames(int(year)):
            a, b = recs.get((prev, old)), recs.get((year, new))
            if not (a and b) or (prev, old, year, new) in renamed_pairs:
                continue
            renamed_pairs.add((prev, old, year, new))
            rel = ["renamed"] + differences(a, b)
            links.append({"from": {"release": prev, "name": old}, "to": {"release": year, "name": new},
                          "relations": rel,
                          "origin": {"origin": "publisher", "source": f"brfss-{year}-calculated",
                                     "location": f"p. {page}",
                                     "note": f"CDC states the rename. The other relations come from comparing the "
                                             f"two years' records (rule brfss_compare_records {RULE_VERSION})."},
                          "evidence": [{"citation": f"BRFSS {year} calculated variables document, p. {page}",
                                        "quote": sentence[:300]}]})
            report.append(f"- {prev}/{old} → {year}/{new}: {', '.join(rel)} (p. {page})")

    # 4. links by judgment (build/links_hand.yaml); they replace the rules for their pairs
    import yaml
    hand = yaml.safe_load((ROOT / "build" / "links_hand.yaml").read_text())
    hand_pairs, judged = set(), []
    for h in hand["links"]:
        a, b = h["from"], h["to"]
        if (a["release"], a["name"]) not in recs or (b["release"], b["name"]) not in recs:
            sys.exit(f"build/links_hand.yaml: no record for {a} or {b}")
        hand_pairs.add((a["release"], a["name"], b["release"], b["name"]))
        link = {"from": a, "to": b, "relations": h["relations"],
                "origin": {"origin": "hand", "author": hand["author"], "date": hand["date"],
                           "source": h["source"], "location": h["location"]},
                "note": " ".join(h["note"].split())}
        if h.get("evidence"):
            link["evidence"] = h["evidence"]
        links.append(link)
        judged.append(f"- {a['release']}/{a['name']} → {b['release']}/{b['name']}: {', '.join(h['relations'])}")

    # 2. same name, identical documentation
    by_name = {}
    for (rel_, name) in recs:
        by_name.setdefault(name, []).append(rel_)
    same, differ, ext = 0, [], 0
    for name, rels in sorted(by_name.items()):
        rels = sorted(rels, key=int)
        for a, b in zip(rels, rels[1:]):
            if (a, name, b, name) in hand_pairs:
                continue
            d = differences(recs[(a, name)], recs[(b, name)])
            if d == ["codes_extended"]:
                ext += 1
                links.append({"from": {"release": a, "name": name}, "to": {"release": b, "name": name},
                              "relations": d,
                              "origin": {"origin": "rule", "rule": "brfss_codes_extended",
                                         "rule_version": RULE_VERSION, "source": f"brfss-{b}-codebook",
                                         "note": "The same name in the next release that has it; the two codebooks "
                                                 "give the same label, question text and range, and every code "
                                                 "in both keeps its label and kind. Codes were only added or removed."}})
                continue
            if d:
                differ.append(f"- `{name}` {a} → {b}: {', '.join(d)}")
                continue
            same += 1
            links.append({"from": {"release": a, "name": name}, "to": {"release": b, "name": name},
                          "relations": ["same_item"],
                          "origin": {"origin": "rule", "rule": "brfss_identical_documentation",
                                     "rule_version": RULE_VERSION, "source": f"brfss-{b}-codebook",
                                     "note": "The same name in the next release that has it, and the two "
                                             "codebooks give the same label, question text, codes, value "
                                             "labels and range."}})

    # 3. derived_from, within a release, from the codebook's notes
    derived = []
    for (rel_, name), r in sorted(recs.items()):
        if r.get("variable_type") != "computed":
            continue
        rngs = r.get("valid_range") or []
        notes = " ".join([v["note"] for v in r.get("values", []) if v.get("note")]
                         + [x["note"] for x in (rngs if isinstance(rngs, list) else [rngs]) if x.get("note")])
        if not notes:
            continue
        mentioned = set(re.findall(r"\b(_?[A-Z][A-Z0-9_]{2,})\b", notes))
        targets = {}
        for m in mentioned:
            fixed = NAME_FIXES.get(m, {}).get("name", m)
            if fixed != name and (rel_, fixed) in recs:
                targets[fixed] = m
        for t, printed in sorted(targets.items()):
            link = {"from": {"release": rel_, "name": name}, "to": {"release": rel_, "name": t},
                    "relations": ["derived_from"],
                    "origin": {"origin": "publisher", "source": f"brfss-{rel_}-codebook",
                               "note": f"{name}'s codebook notes name {printed} (names read from the notes by "
                                       f"rule brfss_notes_inputs {RULE_VERSION})."}}
            if printed != t:
                link["note"] = f"The notes print {printed}: {NAME_FIXES[printed]['note']}"
            links.append(link)
            derived.append(f"{rel_}/{name} → {t}")

    with open(META / "links.jsonl", "w") as f:
        for l in links:
            f.write(json.dumps(l, ensure_ascii=False) + "\n")

    # Concepts that change name without a stated rename
    sys.path.insert(0, str(ROOT / "build"))
    from build_records import name_in
    spec = yaml.safe_load((ROOT / "build" / "slice.yaml").read_text())
    for cid, c in spec["concepts"].items():
        names = [(str(y), name_in(c, y)) for y in range(spec["years"][0], spec["years"][1] + 1)]
        names = [(y, n) for y, n in names if n and (y, n) in recs]
        for (ya, na), (yb, nb) in zip(names, names[1:]):
            if na != nb and (ya, na, yb, nb) not in renamed_pairs | hand_pairs:
                unlinked.append(f"- `{cid}`: {ya}/{na} → {yb}/{nb}, no rename stated in the {yb} "
                                "calculated-variables document")

    lines = ["# Links report: BRFSS slice", "", "Generated by `build/build_links.py`. Do not edit.", "",
             f"- Links: {len(links)}: {len(report)} renames CDC states, {same} same name with identical "
             f"documentation (rule), {ext} codes_extended (rule), {len(derived)} derived_from from the codebook's notes, {len(judged)} by "
             "judgment (build/links_hand.yaml)", "",
             "## Renames CDC states (calculated-variables documents)", ""] + (report or ["None."]) + [
             "", "## Name changes with no stated rename (not linked)", ""] + (unlinked or ["None."]) + [
             "", "## Same name, documentation differs (not linked)", ""] + (differ or ["None."]) + [
             "", "## By judgment (build/links_hand.yaml)", ""] + (judged or ["None."]) + [
             "", "## derived_from", ""] + [f"- {d}" for d in derived]
    (ROOT / "build" / "links_report.md").write_text("\n".join(lines) + "\n")
    print(f"{len(links)} links", file=sys.stderr)


if __name__ == "__main__":
    main()
