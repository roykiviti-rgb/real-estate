"""Read new statement numbers again from physical PDF word positions (not extractor tokens).

Compare the signed row/column intersections to the records before any aggregation. An
unreadable number, displaced footnote or scan must have a specific reviewed resolution.
Manual entries and their source images are checked separately against the review log.
"""
import argparse
from collections import Counter
import hashlib
import re
import sys

import pymupdf

from maya import D, ROOT, W, digest, load
from review import R


def read_cell(raw):
    raw = re.sub(r"[\s\u200e\u200f]+", "", raw)
    raw = re.sub(r"[()]*\*+[()]*", "", raw)
    if not raw.strip("–—-,.−"):
        return 0
    core = raw.replace(",", "").replace("−", "-")
    if not re.fullmatch(r"(?:\(\d+\)|\)\d+\(|-?\d+|\d+-)", core):
        return None
    v = int(re.sub(r"\D", "", core))
    return -v if re.search(r"[()-]", core) else v


def word_cells(words, info, box):
    # Column boundaries: mid-gap between adjacent numeric bands, in PDF points.
    spans = sorted(info["spans"])
    bounds = [spans[0][0] - 12] + [(a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])] + [spans[-1][1] + 12]
    tokens = [[] for _ in spans]
    for x0, y0, x1, y1, token, *_ in words:
        if not box[1] <= (y0 + y1) / 2 < box[3]:
            continue
        if not re.fullmatch(r"[\d,.\-–—−()*\u200e\u200f]+", token):
            continue
        for col, (a, b) in enumerate(zip(bounds, bounds[1:])):
            if a <= (x0 + x1) / 2 < b:
                tokens[col].append((x0, token))
                break
    raw = ["".join(w for _, w in sorted(group)) for group in tokens]
    return raw[::-1] if info["layout"] == "rtl" else raw


def clipped_hash(doc, p, box):
    im = R.render(doc[p - 1], pymupdf.Rect(box), R.DPI_ZOOM)
    return hashlib.sha256(im.tobytes()).hexdigest()


def review_identity(d):
    # Exclude prose-only fields; bind values, economic classifications, signs,
    # source labels, crop geometry and column identities to the actual review.
    import json
    snap = {k: d[k] for k in ("issuer", "quarter", "source_file", "report_id", "columns", "units",
                              "cf_pages", "fin_pages", "geometry")}
    snap["rows"] = [{k: l.get(k) for k in ("page", "text", "values", "resolved", "bbox",
                                          "section", "info", "sign_flipped")} for l in d["lines"] + d["outside"]]
    # Policy citations qualify the classification, including when a component is not separately allocated.
    if any(o.get("policy_note") for o in d["outside"]):
        snap["policies"] = [o.get("policy_note") for o in d["outside"]]
    return hashlib.sha256(json.dumps(snap, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def check(early=False):
    counts = Counter()
    problems = []
    reviewed = load(D / "word_exceptions.json") if (D / "word_exceptions.json").exists() else {}
    used = set()
    for key, rel in load(D / "source_additions.json")["sources"].items():
        d = load(W / "data" / f"{key}.json")
        source = ROOT / rel
        review = d.get("verified") or {}
        if not early and not (review.get("status") == "verified"
                              and review.get("pages_viewed") == d["cf_pages"]
                              and review.get("source_sha256") == digest(source)
                              and review.get("review_sha256") == review_identity(d)):
            problems.append((key, "source, data or verification changed"))
        counts["statements"] += 1
        with pymupdf.open(source) as doc:
            pages = {p: doc[p - 1].get_text("words") for p in d["cf_pages"]}
            for j, line in enumerate(d["lines"] + d["outside"], 1):
                page, box = line["page"], line["bbox"]
                values = line["values"]
                if len(values) != len(d["columns"]) or not box or not all(type(v) in (float, int) for v in values):
                    problems.append((key, j, "missing coordinate or amount"))
                    continue
                counts["values"] += len(values)
                if not pages[page]:
                    if (d["mode"] != "manual" or not early and
                            clipped_hash(doc, page, box) != review.get("bands_rgb_sha256", {}).get(str(j))):
                        problems.append((key, j, "unverified image-only row"))
                    counts["image_only"] += len(values)
                    continue
                raw = word_cells(pages[page], d["page_info"][str(page)], box)
                if len(raw) != len(values):
                    problems.append((key, j, page, "wrong column count", raw, values))
                    continue
                for c, (token, value) in enumerate(zip(raw, values), 1):
                    code = f"{key}/{j}/{c}"
                    expected = -value if line.get("sign_flipped") else value
                    if line.get("sign_flipped"):
                        counts["mixed_sign_rule"] += 1
                    if read_cell(token) == expected:
                        counts["word_match"] += 1
                    elif (code in reviewed and reviewed[code]["token"] == token and
                          reviewed[code]["printed"] == expected and reviewed[code].get("reason")):
                        counts["visual_exception"] += 1
                        used.add(code)
                    else:
                        problems.append((code, page, token, expected))
    if used != set(reviewed):
        problems.append(("stale exceptions", sorted(set(reviewed) - used)))
    print(dict(counts), "problems", len(problems))
    for problem in problems[:60]:
        print(problem)
    if problems:
        sys.exit(1)
    return counts


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--preliminary", action="store_true", help="word comparison only, before signing reviewed records")
    check(cli.parse_args().preliminary)
