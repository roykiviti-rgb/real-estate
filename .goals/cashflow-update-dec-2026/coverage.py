"""Reconcile the saved public responses to the original universe, versions and physical PDFs.

Default mode is offline and read-only. --write materializes the dated overlay and CSV.
Only --supplied needs the user's original folder (read-only; its path is never recorded).
"""
import argparse
import csv
import io
import re
from collections import Counter
from pathlib import Path

import openpyxl
import pymupdf

from maya import D, ROOT, W, CUTOFF, PERIODS, baseline, check_root, digest, folders, load, save
from review import IPO, L, X

HALF = {111: 1, 584: 1, 673: 1, 1331: 1, 1703: 2}
FIN_FORMS = {"ת930", "ת939"}
ALT = {
    "1785586-01": ("נספח – הערכת שווי", "הקצאת עלות רכישה (PPA), בוני התיכון."),
    "1785285-01": ("מכתב שמאי", "מכתב לעניין שומת מקרקעין, לא הדוח המלא. הדוח הפעם בקובץ 00."),
    "1783804-01": ("נספח – הערכת שווי", "מכתב הסכמה והערכת שווי לצורך הקצאת עלות רכישה."),
    "1783262-01": ("נספח – שומה", "שומת מקרקעין לבית גבאי."),
    "1783744-01": ("נספח – דוחות כספיים של חברה מוחזקת", "סלע איסתא נדל״ן ישראלי בע״מ, לא איסתא נכסים."),
    "1783699-01": ("נספח – מכתבי מעריך שווי", "מכתבים הנוגעים להערכת שווי בנכסי תדהר."),
    "1785787": ("תרגום לאנגלית", "התרגום מפנה במפורש לדוח העברי מ-26.11 (1784312), ואינו תיקון."),
    "1745688-01": ("שומה לגרסה קודמת", "הערכת שווי שצורפה לדיווח שהוחלף ב-1746287."),
    "1744045": ("תשקיף קודם", "הוחלף בתיקון 1749498; דוח מרץ בעמ׳ 458–459, סכומי המימון זהים."),
    "1749498": ("תיקון תשקיף – פירוט שינויים", "התשקיף המלא עם דוחות מרץ נמצא בקובץ 01."),
    "1744706": ("תשקיף קודם", "הוחלף בתיקון 1752266; דוח מרץ בעמ׳ 489–490, סכומי המימון זהים."),
    "1752266": ("תיקון תשקיף – פירוט שינויים", "התשקיף המלא עם דוחות מרץ נמצא בקובץ 01."),
    "1744960": ("תשקיף – מקור קודם", "הדוח המקורי למרץ בעמ׳ 363–364. התיקון ת939 בדיווח 1771495 כבר נבחר בבסיס; שורות המימון זהות."),
}
CORRECTIONS = {
    "1744415": "1744790", "1767630": "1767668", "1741441": "1741645",
    "1782850": "1782871", "1745688": "1746287", "1785717": "1786073",
    "1744722": "1745084", "1781300": "1781538",
}
for old, new in CORRECTIONS.items():
    ALT[old] = ("גרסה קודמת – לא בשימוש", f"הוחלפה בדיווח מתקן {new}. סכומי שורות המימון זהים.")


def require(condition, *message):
    if not condition:
        raise ValueError(message)


def reconcile(f):
    """Hash supplied duplicates and compare all IDs, not the order or a fuzzy spelling."""
    candidates = list(f.glob("*/maya-handoff/inputs"))
    require(len(candidates) == 1, "expected one supplied MAYA input folder")
    inputs = candidates[0]
    book = inputs / "batch2_input.xlsx"
    tsv = inputs / "companies_batch2.tsv"
    wb = openpyxl.load_workbook(book, read_only=True)
    ids = [int(r[1]) for r in list(wb.worksheets[0].values)[1:] if r[1] is not None]
    wb.close()
    with tsv.open(encoding="utf-8-sig") as stream:
        aliases = list(csv.reader(stream, delimiter="\t"))[1:]
    alias_ids = [int(r[1]) for r in aliases if len(r) > 1 and r[1].isdigit()]
    require(len(ids) == len(set(ids)) == 86 and set(ids) == set(folders()) == set(alias_ids), "universe differs")
    orig = inputs.parents[1] / "נדל_ן ובינוי - מחזור 2"
    base = baseline()
    on_disk = {str(p.relative_to(orig)) for parent in orig.iterdir()
               if parent.is_dir() and not parent.name.startswith(".") for p in parent.rglob("*.pdf")
               if "צילומי מסך תזרים מימון" not in p.name}
    require(on_disk == set(base), "supplied issuer reports differ", on_disk ^ set(base))
    require(all(digest(orig / p) == h for p, (_, h) in base.items()), "original source bytes differ")
    other = []
    with (f / "אינדקס דוחות.csv").open(encoding="utf-8-sig") as stream:
        for row in list(csv.reader(stream))[1:]:
            issuer, rid = int(row[1]), row[4]
            h = digest(f / row[9])
            match = [p for p, (_, sha) in base.items() if p.startswith(f"{issuer} - ")
                     and p.endswith(f"_{rid}.pdf") and sha == h]
            require(len(match) == 1 and h == row[11].lower(), "additional report", issuer, rid)
            other.append(dict(issuer=issuer, report_id=rid, sha256=h))
    require(len(other) == 8, "duplicate inventory")
    h = digest(orig / L.MASTER_NAME)
    require(h == "fbe7b691db912ce0df9994ef427560eaafc8a21bf64c4e9a45569300f7828ef8", "original master changed")
    return dict(master_sha256=h, baseline_count=len(base), batch2_sha256=digest(book), tsv_sha256=digest(tsv),
                issuer_ids=sorted(ids), alias_1039=[r[0] for r in aliases if r[1] == "1039"],
                supplied_duplicates=other)


def selected_and_files(reg, pros, linked):
    base = baseline()
    previous = load(W / "roles.json")
    require(len(base) == 178 and set(base) == set(previous["files"]), "baseline")
    require(reg["cutoff_il"] == CUTOFF.isoformat() and set(map(int, reg["issuers"])) == set(folders()), "scope")
    groups, docs, selects = reg["issuers"], reg["reports"], {}
    listed = set()
    for i, dates in groups.items():
        require(set(dates) == set(PERIODS), "incomplete period queries", i)
        for q, result in dates.items():
            hits = result["hits"]
            require(result["pages"] == len(hits) // 30 + 1, "pagination", i, q)
            candidates = []
            for hit in hits:
                rid = str(hit["id"])
                require(hit["companyId"] == int(i) and hit["year"] == 2026, "hit identity", rid)
                if hit["publishDate"][:10] > CUTOFF.isoformat():
                    continue
                report = docs[rid]
                require(rid not in listed and report["reporterId"] == int(i) and
                        report["publishDate"] == hit["publishDate"] and report["reference"], "detail", rid)
                listed.add(rid)
                if report["formId"] in FIN_FORMS:
                    require(report["period_end"] == PERIODS[q] and report["files"], "period/form", rid)
                    candidates.append(rid)
                elif report["formId"] == "ת950":
                    require("iXBRL" in report["title"] and not report["files"], "new supplemental report", rid)
                else:
                    require(rid == "1785787" and "translated version" in report["title"], "new type", rid)
            key = f"{i}_{q}"
            if not candidates:
                require(q == "Annual" or (int(i) in HALF and q in ("Q1", "Q3"))
                        or (i in IPO and q == "Q1") or key == "2360_Q3", "unknown gap", key)
                continue
            require(q != "Annual", "review any new annual report")
            current = max(candidates, key=lambda x: docs[x]["publishDate"])
            for alt in set(candidates) - {current}:
                require(CORRECTIONS.get(alt) == current, "unclassified prior version", key, alt)
            if key in previous["sources"]:
                path = previous["sources"][key]
                require(path in [f["path"] for f in docs[current]["files"]], "new historical version", key)
            else:
                require(q == "Q3", "review non-Q3 addition", key)
                path = docs[current]["files"][0]["path"]
            selects[key] = path
    require(listed == set(docs), "unmatched finance documents")
    for old, new in CORRECTIONS.items():
        require({str(c["id"]) for c in docs[new]["correctives"]} == {old, new}, "chain", new)
    require(set(pros) == {"1744045", "1749498", "1745117", "1744960", "1744222", "1744706", "1752266", "1745130"},
            "unreviewed prospectus")
    for i, (rid, pages, _) in IPO.items():
        doc = pros[rid.split("-")[0]]
        require(doc["reporterId"] == int(i) and doc["publishDate"][:10] <= reg["cutoff_il"], "IPO", rid)
        matches = [f["path"] for f in doc["files"] if f["path"].endswith(f"_{rid}.pdf")]
        require(len(matches) == 1, "prospectus file", i)
        selects[f"{i}_Q1"] = matches[0]
    require(linked["publisher"] == 434 and linked["issuer"] == 2360 and linked["report"] == 1784312 and
            linked["sha256"] == docs["1784312"]["files"][0]["sha256"], "linked issuer")
    selects["2360_Q3"] = linked["path"]
    require(len(selects) == 248 and len(set(selects.values())) == 248, "statement count")
    files = {}
    for doc in list(docs.values()) + list(pros.values()):
        require(doc["publishDate"][:10] <= reg["cutoff_il"], "outside cutoff", doc["id"])
        for f in doc["files"]:
            require(f["path"] not in files, "duplicate path", f["path"])
            files[f["path"]] = (doc, f)
    files[linked["path"]] = files[selects["434_Q3"]]
    require(set(base) <= set(files), "missing original file")
    overlay = {"sources": {k: v for k, v in selects.items() if k not in previous["sources"]}, "files": {}}
    for path, (rec, f) in files.items():
        p = ROOT / path
        m = re.fullmatch(r"(\d+)_.+_2026_(Q[123])_(\d+)(-\d+)?\.pdf", p.name)
        require(m and p.parent.parent == ROOT and p.parent.name == folders()[int(m[1])] and str(rec["id"]) == m[3],
                "path or report id", path)
        i, q, rid, suffix = m.groups()
        require(int(i) == rec["reporterId"] or path == linked["path"], "entity", i, rid)
        require(digest(p) == f["sha256"] and p.stat().st_size == f["bytes"], "source hash/size", path)
        with pymupdf.open(p) as pdf:
            require(len(pdf) == f["pages"] and not pdf.needs_pass and not pdf.is_repaired, "file structure", path)
        if path in base:
            require(base[path] == (f["bytes"], f["sha256"]), "baseline content", path)
            continue
        entry = dict(issuer=i, folder=p.parent.name, file=p.name, quarter=q, report_id=rid, suffix=suffix or "",
                     pages=f["pages"], sha256=f["sha256"], bytes=f["bytes"], url=f["url"],
                     publication=rec["publishDate"], used=path in selects.values())
        if entry["used"]:
            entry.update(role=L.ROLE_MAIN, note="דוח רבעוני מלא.")
            if q == "Q1":
                lead = "תשקיף מתוקן" if suffix else "תשקיף"
                entry.update(prospectus=True, note=f"דוחות מרץ 2026 שצורפו ל{lead} החברה.")
            elif i == "2360":
                entry.update(publisher=434, note="דוח אקרו שצורף לדיווח ישראל קנדה לאחר המיזוג; ראו דוח סקירה בעמ׳ 178.")
        else:
            role, note = ALT[rid + (suffix or "")]
            entry.update(role=role, note=note)
        overlay["files"][path] = entry
    require(len(files) == 285 and len(overlay["sources"]) == 86, "unexpected source counts")
    return selects, files, overlay


def table(reg, selects, files, overlay):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("issuer", "company", "period", "period_end", "finance_ids", "status", "reason", "publisher",
                     "published_il", "report_id", "form", "reference", "maya_url", "pdf_url", "relative_path",
                     "sha256", "cash_flow_pages", "financing_pages", "period_columns"))
    for iss, folder in sorted(folders().items()):
        for tag, end in PERIODS.items():
            key = f"{iss}_{tag}"
            hits = reg["issuers"][str(iss)][tag]["hits"]
            start = [iss, L.restore_quotes(folder.split(" - ", 1)[1]), tag, end, "|".join(str(h["id"]) for h in hits)]
            if tag == "Annual":
                require(not hits, "unreviewed annual", iss)
                writer.writerow(start + ["not_due", "תקופת הדוח טרם הסתיימה ב-21.12.2026; תוצאת מאיה ריקה."] + [""] * 12)
                continue
            if iss in HALF and tag != "Q2":
                rec, _ = files[selects[f"{iss}_Q2"]]
                require(not hits and "חצי שנתי" in rec["subject"], "non-filing not supported", key)
                writer.writerow(start + ["semiannual", f"אין דיווח רבעוני נפרד; טופס המחצית ועמ׳ {HALF[iss]} בדוח Q2.",
                                         iss, rec["publishDate"], rec["id"], rec["formId"], rec["reference"],
                                         rec["url"]] + [""] * 6)
                continue
            rel = selects[key]
            doc, file = files[rel]
            report = load(W / "data" / (key + ".json"))
            require(report["source_file"] == Path(rel).name and report["report_id"] == str(doc["id"])
                    and report["quarter"] == tag and int(report["issuer"]) == iss, "record", key)
            reasons = []
            if key in overlay["sources"]:
                reasons.append(overlay["files"][rel]["note"])
            elif iss in HALF:
                reasons.append("טופס ת930: דוח חצי שנתי, כולל נתוני השוואה כפי שדווחו.")
            else:
                reasons.append("נשמר מקור מאושר; מזהה הקובץ תואם לרישום הרשמי.")
            for h in hits:
                rid = str(h["id"])
                if rid in CORRECTIONS:
                    reasons.append(f"{rid} הוחלף בדיווח מתקן {CORRECTIONS[rid]}.")
                if reg["reports"][rid]["formId"] == "ת950":
                    reasons.append(f"{rid}: דיווח iXBRL משלים, ללא PDF חלופי.")
                if rid == "1785787":
                    reasons.append("1785787 תרגום בלבד.")
            if iss == 2559 and tag == "Q1":
                reasons.append("ת939: נבחר 01 כמו בבסיס, 00 תמצית ו-02 גרסה נוספת.")
            if iss == 1829:
                reasons.append("דוח מלא בקובץ 00." if tag == "Q3" else "דוח מלא בקובץ 01.")
            writer.writerow(start + ["selected", " ".join(reasons), doc["reporterId"], doc["publishDate"],
                                     doc["id"], doc["formId"], doc.get("reference", ""), doc["url"], file["url"],
                                     rel, file["sha256"], L.page_range_text(report["cf_pages"]),
                                     L.page_range_text(report["fin_pages"]), len(report["columns"])])
    return stream.getvalue()


def verify_versions(reg):
    docs = {**reg["reports"], **load(D / "prospectuses.json")}
    variants = {**CORRECTIONS, "1744045": "1749498", "1744706": "1752266", "1744960": "1771495"}
    rows = []
    for old, new in variants.items():
        src = docs[old]
        path = ROOT / src["files"][0]["path"]
        i = str(src["reporterId"])
        q = re.search(r"_(Q\d)_", path.name)[1]
        chosen = load(W / "data" / f"{i}_{q}.json")
        pages = {"1744045": [458, 459], "1744706": [489, 490], "1744960": [363, 364]}.get(old)
        alt = X.extract(str(path), i, q, path.parent.name, path.name, pages=pages)
        require(chosen["report_id"] == new and
                [l["values"] for l in alt["lines"]] == [l["values"] for l in chosen["lines"]],
                "review difference between versions", i, old, new)
        rows.append(dict(issuer=int(i), quarter=q, prior=old, selected=new, prior_pages=alt["cf_pages"],
                         selected_pages=chosen["cf_pages"], same_financing_vectors=True,
                         prior_and_selected_totals=chosen["total"], reason=docs[new]["title"]))
    return rows


def check_histories(reg):
    feed = load(D / "announcements.json")
    supplement = load(D / "supplementary.json")
    pros = load(D / "prospectuses.json")
    require(set(feed["issuers"]) == set(reg["issuers"]), "incomplete issuer search")
    require(feed["query"] == {"fromDate": "2026-04-01", "toDate": CUTOFF.isoformat(), "limit": 30},
            "secondary date range")
    for i, listing in feed["issuers"].items():
        seen = {str(a["id"]) for a in listing["references"]}
        expected = {str(row["id"]) for query in reg["issuers"][i].values() for row in query["hits"]
                    if row["publishDate"][:10] <= reg["cutoff_il"]}
        expected.update(k for k, doc in pros.items() if doc["reporterId"] == int(i))
        require(expected <= seen, "not confirmed by company search", i, expected - seen)
        for ref in listing["references"]:
            key = str(ref["id"])
            if key in expected:
                require((reg["reports"].get(key) or pros[key])["publishDate"] == ref["publishDate"],
                        "publication date", key)
            elif ref["formId"] in FIN_FORMS | {"ת935", "ת950"}:
                extra = supplement[key]
                require(extra["issuer"] == int(i) and ("2025" in extra["title"] or
                        key in {"1734428", "1766610"}), "unresolved reporting form", key)
    print("public company histories", len(feed["issuers"]), "announcements considered",
          sum(v["total"] for v in feed["issuers"].values()), "matched all finance & IPO references")


def main():
    check_root()
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    p.add_argument("--supplied", type=Path)
    p.add_argument("--versions", action="store_true")
    args = p.parse_args()
    reg = load(D / "register.json")
    check_histories(reg)
    selects, files, overlay = selected_and_files(reg, load(D / "prospectuses.json"), load(D / "linked.json"))
    checks = {"source_additions.json": overlay}
    if args.supplied:
        checks["reconciliation.json"] = reconcile(args.supplied)
    if args.versions:
        checks["versions.json"] = verify_versions(reg)
    for name, content in checks.items():
        if args.write:
            save(D / name, content)
        else:
            require(load(D / name) == content, "registry has drifted", name)
    data = table(reg, selects, files, overlay)
    if args.write:
        (D / "coverage.csv").write_text(data, encoding="utf-8-sig", newline="\n")
    else:
        require((D / "coverage.csv").read_text(encoding="utf-8-sig") == data, "stale coverage table")
    print("issuers", len(reg["issuers"]), "period queries", len(data.splitlines()) - 1,
          "finance references", len(reg["reports"]), "local source paths", len(files),
          "selected", Counter(k.split("_")[1] for k in selects), "new", len(overlay["sources"]))


if __name__ == "__main__":
    main()
