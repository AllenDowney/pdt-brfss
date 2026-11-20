"""Build metadata/histories.jsonl: each variable's codes across the years, from the yearly codebooks.

Usage:
    python build/build_histories.py      (after build_records.py and build_links.py)

The BRFSS has no matrix of codes by year like the FARS manual's (STANDARD.md §5.4): each
year's codebook documents that year. So these histories are assembled by rule,
brfss_histories_from_codebooks 0.1, from the records, which come from the codebooks:

- One history per chain of names the links connect across consecutive years: the same name,
  or a rename CDC states (links with origin publisher and relation renamed). A name change
  CDC doesn't state starts a new history, so a history never asserts more continuity than
  the links do.
- Periods are runs of consecutive years whose codes and labels are the same.
- Attributes are the codebooks' rows, matched across years by label with skip instructions
  removed and case and spacing ignored ("No—Go to Section 07.05 USENOW3" is "No"). The label
  kept is the most recent year's, verbatim. A code a year doesn't list is null.
- Not included: variables without codes (identifiers, weights, ranges only) and the BLANK
  row ("Not asked or Missing"), which the codebook prints only in years when it occurs.
"""

import collections
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
META = ROOT / "metadata"
RULE = {"origin": "rule", "rule": "brfss_histories_from_codebooks", "rule_version": "0.1"}
SKIP = re.compile(r"\s*(?:—|–|--)\s*(?:go to|if|skip)\b.*$", re.I)


def norm(label):
    return re.sub(r"\s+", " ", SKIP.sub("", label or "").replace("’", "'")).strip().lower()


def load():
    recs = {}
    for path in sorted((META / "releases").glob("*/variables.jsonl")):
        for line in path.read_text().splitlines():
            r = json.loads(line)
            recs[(r["release"], r["name"])] = r
    links = [json.loads(l) for l in (META / "links.jsonl").read_text().splitlines()]
    return recs, links


def chains(recs, links):
    """Lists of (release, name), consecutive years joined by same-name or stated-rename links."""
    nxt = {}
    for l in links:
        a, b = (l["from"]["release"], l["from"]["name"]), (l["to"]["release"], l["to"]["name"])
        if a[0] == b[0]:
            continue                      # derived_from, within a release
        if l["origin"]["origin"] == "publisher" or a[1] == b[1]:
            nxt[a] = b
    # same name in consecutive years also joins when the documentation differs (no link was
    # written, but the name continues in the publisher's files)
    by_name = collections.defaultdict(list)
    for rel, name in recs:
        by_name[name].append(rel)
    for name, rels in by_name.items():
        rels = sorted(rels, key=int)
        for a, b in zip(rels, rels[1:]):
            nxt.setdefault((a, name), (b, name))
    has_prev = set(nxt.values())
    out = []
    for start in sorted(recs, key=lambda k: (k[1], int(k[0]))):
        if start in has_prev:
            continue
        chain, cur = [start], start
        while cur in nxt:
            cur = nxt[cur]
            chain.append(cur)
        out.append(chain)
    return out


def codes_of(rec):
    return [(v["code"], v.get("label")) for v in rec.get("values", [])
            if v["kind"] != "unresolved" and v["code"] != "." and v.get("label")]


def history(chain, recs):
    rows = [(rel, name, codes_of(recs[(rel, name)])) for rel, name in chain]
    if not any(c for _, _, c in rows) or any(len(c) > 60 for _, _, c in rows):
        return None                       # no codes, or a code list (states) that a history adds nothing to
    periods, signatures = [], []
    for rel, name, codes in rows:
        sig = tuple(sorted((str(c), norm(l)) for c, l in codes))
        if signatures and sig == signatures[-1] and int(rel) == periods[-1]["to"] + 1:
            periods[-1]["to"] = int(rel)
        else:
            periods.append({"from": int(rel), "to": int(rel)})
            signatures.append(sig)
    order, label_of = [], {}
    for rel, name, codes in rows:
        for c, l in codes:
            k = norm(l)
            if k not in label_of:
                order.append(k)
            label_of[k] = l                # the latest year's label, verbatim
    attributes = []
    for k in order:
        per = []
        for sig in signatures:
            hit = [c for c, l in sig if l == k]
            per.append(_code(hit[0]) if hit else None)
        attributes.append({"label": label_of[k], "codes": per})
    names, cur = [], None
    for rel, name, _ in rows:
        if cur and cur["name"] == name:
            cur["waves"]["to"] = int(rel)
        else:
            cur = {"name": name, "waves": {"from": int(rel), "to": int(rel)}}
            names.append(cur)
    last_rel, last_name = chain[-1]
    return {"id": last_name, "name": last_name, "label": recs[(last_rel, last_name)].get("label"),
            "names": names, "periods": periods, "attributes": attributes,
            "origin": dict(RULE, note="Assembled from the yearly codebooks' value tables (one release each); "
                                      "the BRFSS prints no matrix of codes by year.")}


def _code(text):
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


def main():
    recs, links = load()
    out, ids = [], collections.Counter()
    for chain in chains(recs, links):
        h = history(chain, recs)
        if not h:
            continue
        ids[h["id"]] += 1
        if ids[h["id"]] > 1:               # the same name in two unconnected chains
            h["id"] = f"{h['id']}-{h['periods'][0]['from']}"
        out.append(h)
    with open(META / "histories.jsonl", "w") as f:
        for h in out:
            f.write(json.dumps(h, ensure_ascii=False) + "\n")
    changed = [h for h in out if len(h["periods"]) > 1]
    print(f"{len(out)} histories, {len(changed)} with more than one period")


if __name__ == "__main__":
    main()
