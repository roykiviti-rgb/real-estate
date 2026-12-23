# -*- coding: utf-8 -*-
"""Consistency checks C1–C3 (goal R9) over final report data (data/<issuer>_<Q>.json).

Usage (from any directory):
  python checks.py [--issuers 1618 1039 ...] [--verified-only] [--out <result.json>]
Default scope: every issuer with final data. Results are written in the update's
.scratch folder (checks_result.json + checks_summary.txt) unless --out is given.
Exit 0 only with no unexplained mismatch, item, disclosure or N/A.

Explanations of genuine differences (restatement, reclassification, source rounding) live in
  work/overrides/<issuer>_checks.json   {"<check>|<issuer>|<period label>|<key>": "explanation", ...}
(one file per company – batch builders write only their own issuers' files) and, for Phase C,
  work/check_explanations.json          (same format, global).
For C1 a report-specific key is also accepted (and tried first), because the same column label can occur
in both reports:  "C1|<issuer>|Q1 2026|<period label>|total".
C2-item and C2/C3-info differences are informational, including when totals differ.
The December update uses the report-pair-specific explanations.json under L.UPDATE.
"""
import sys

sys.dont_write_bytecode = True
import argparse  # noqa: E402
import glob  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
from itertools import combinations

import fcf_lib as L  # noqa: E402

KEYS = [str(i) for i in range(1, 15)] + ["other", "total", "interest", "dividend"]


def load_all(issuers=None, include_unverified=True):
    out = {}
    for p in sorted(glob.glob(os.path.join(L.DATA_DIR, "*_Q*.json"))):
        m = re.fullmatch(r"(\d+)_(Q[123])\.json", os.path.basename(p))
        if not m or (issuers and m.group(1) not in issuers):
            continue
        d = L.load_json(p)
        if not include_unverified and not d.get("verified"):
            continue
        out.setdefault(m.group(1), {})[m.group(2)] = d
    return out


def col_values(d, k):
    v = {i: d["items"][i][k] for i in d["items"]}
    v["other"] = d["other"][k]
    v["total"] = d["total"][k]
    for star in ("interest", "dividend"):
        v[star] = d["info"][star]["values"][k]
    return v


def find_col(d, months, end):
    hits = [k for k, c in enumerate(d["columns"]) if c["months"] == months and c["end"] == end]
    return hits[0] if hits else None


def key_label(key):
    if key == "interest":
        return L.INFO_INT_LABEL
    if key == "dividend":
        return L.INFO_DIV_LABEL
    if key == "total":
        return L.TOTAL_LABEL
    if key == "other":
        return L.OTHER_LABEL
    return f"{key}. {L.ITEM_LABEL[int(key)]}"


def eq(a, b):
    return abs(a - b) < 1e-6


def comparable(first, later):
    """Factor for checks ONLY. All amounts in deliverables retain the printed scale."""
    a, b = first["units"], later["units"]
    if a["currency"] != b["currency"]:
        raise ValueError(f"currency change requires review: {first['issuer']} {a} {b}")
    scale = {"אלפים": 1_000, "מיליונים": 1_000_000}
    return scale[b["units"]] / scale[a["units"]]


def run_checks(data):
    res = []
    for issuer, reps in sorted(data.items(), key=lambda kv: int(kv[0])):
        name = next(iter(reps.values()))["company_name"]
        ver = {q: bool(d.get("verified")) for q, d in reps.items()}
        # C1
        for q, d in sorted(reps.items()):
            for k, c in enumerate(d["columns"]):
                s = sum(d["items"][i][k] for i in d["items"]) + d["other"][k]
                diff = round(s - d["total"][k], 6)
                res.append({"check": "C1", "issuer": issuer, "company": name, "report": d["report_label"],
                            "period": c["label"], "key": "total", "expected": d["total"][k], "actual": s,
                            "diff": diff, "status": "OK" if eq(diff, 0) else "MISMATCH", "verified": ver[q]})
        # C2: adjacent cumulative reports, both years; C3: every common annual pair.
        for q, t in combinations(sorted(reps), 2):
            first, later = reps[q], reps[t]
            factor = comparable(first, later)
            common = dict(issuer=issuer, company=name, report=f"{q} vs {t}", verified=ver[q] and ver[t])
            comparisons = [("C3", 12, "2025-12-31", 12, "2025-12-31")]
            if (q, t) in (("Q1", "Q2"), ("Q2", "Q3")):
                m, a, b = (3, "03-31", "06-30") if q == "Q1" else (6, "06-30", "09-30")
                comparisons.extend(("C2", m, f"{y}-{a}", m + 3, f"{y}-{b}") for y in (2026, 2025))
            for chk, months, end, n, finish in comparisons:
                period = L.period_label(months, end)
                ia, ib = find_col(first, months, end), find_col(later, n, finish)
                iq = find_col(later, 3, finish) if chk == "C2" else None
                if ia is None or ib is None or (chk == "C2" and iq is None):
                    res.append(dict(common, check=chk, period=period, key="total", status="N/A",
                                    note="אין בדוחות את כל העמודות הנדרשות להשוואה"))
                    continue
                va, vb = col_values(first, ia), col_values(later, ib)
                vq = col_values(later, iq) if iq is not None else {}
                for key in KEYS:
                    expected = round((vb[key] - vq.get(key, 0)) * factor, 6)
                    diff = round(va[key] - expected, 6)
                    typ = (chk + "-info" if key in ("interest", "dividend") else
                           "C2-item" if chk == "C2" and key != "total" else chk)
                    status = "OK" if eq(diff, 0) else ("INFO" if "-" in typ else "MISMATCH")
                    res.append(dict(common, check=typ, period=period, key=key, expected=expected,
                                    actual=va[key], diff=diff, status=status))
    return res


def explanations(issuers=None):
    """Global work/check_explanations.json + per-company work/overrides/<issuer>_checks.json."""
    out = {}
    p = os.path.join(L.WORK, "check_explanations.json")
    if os.path.exists(p):
        out.update(L.load_json(p))
    for f in sorted(glob.glob(os.path.join(L.OVERRIDES_DIR, "*_checks.json"))):
        iss = os.path.basename(f).split("_")[0]
        if issuers and iss not in issuers:
            continue
        out.update({k: v for k, v in L.load_json(f).items() if not k.startswith("_")})
    new = os.path.join(L.UPDATE, "explanations.json")
    if os.path.exists(new):
        out.update(L.load_json(new))
    return out


def expl_key(r):
    return f"{r['check']}|{r['issuer']}|{r['period']}|{r['key']}"


def expl_key_report(r):
    """Report-specific key, e.g. 'C1|2533|Q1 2026|שנה שהסתיימה ב-31.12.2025|total' (C1 only: the same column
    label can occur in both reports)."""
    return f"{r['check']}|{r['issuer']}|{r.get('report', '')}|{r['period']}|{r['key']}"


def explain(expl, r):
    """Explanation of a check row: the report-specific key first, then the generic key."""
    if r.get("status") == "OK":
        return ""
    exact = expl.get(expl_key_report(r))
    if exact or "Q3" in r["report"]:
        return exact or ""
    return expl.get(expl_key(r), "")


def summary(res):
    out = []
    for chk in ("C1", "C2", "C2-item", "C2-info", "C3", "C3-info"):
        rs = [r for r in res if r["check"] == chk]
        if not rs:
            continue
        cnt = {}
        for r in rs:
            cnt[r["status"]] = cnt.get(r["status"], 0) + 1
        out.append(f"{chk}: " + ", ".join(f"{k}={v}" for k, v in sorted(cnt.items())))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--issuers", nargs="*")
    ap.add_argument("--verified-only", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("issuers_pos", nargs="*", help=argparse.SUPPRESS)   # backward compatible: checks.py 1618 1039
    a = ap.parse_args()
    issuers = (a.issuers or []) + (a.issuers_pos or []) or None
    data = load_all(issuers, include_unverified=not a.verified_only)
    res = run_checks(data)
    expl = explanations(issuers)
    unexplained = []
    for r in res:
        r["explanation"] = explain(expl, r)
        if r["status"] != "OK" and not r["explanation"]:
            unexplained.append(r)
    out = a.out or os.path.join(L.run_dir("checks"), "checks_result.json")
    L.save_json(res, out)
    lines = summary(res)
    unver = sorted({r["issuer"] for r in res if not r.get("verified")}, key=int)
    if unver:
        lines.append(f"NOTE: unverified (auto/draft) data included for issuers: {' '.join(unver)}")
    for r in res:
        if r["status"] in ("MISMATCH", "INFO", "N/A"):
            lines.append(f"  {r['check']} {r['issuer']} {r['period']} {key_label(r['key'])}: expected={r.get('expected')} "
                         f"actual={r.get('actual')} diff={r.get('diff')} [{r['status']}] {r.get('explanation', '')}")
    lines.append(f"unexplained mismatches: {len(unexplained)}")
    txt = "\n".join(lines)
    sp = os.path.splitext(out)[0] + "_summary.txt"
    with open(sp, "w", encoding="utf-8") as f:
        f.write(txt)
    print("\n".join(lines[:6]))
    print(f"unexplained mismatches: {len(unexplained)}")
    print("result:", out)
    print("summary:", sp)
    sys.exit(1 if unexplained else 0)


if __name__ == "__main__":
    main()
