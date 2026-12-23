"""Offline regression gate for the December disclosure review, also called by audit.py.

Check the actual published policy pages, not just agreement with an override.
Compare *all* master cells with Builder 1, including all newly added financial
values and both flags. The separate baseline audit still starts at 31ca7b2.
"""
from collections import Counter
from io import BytesIO
import re
import subprocess

from openpyxl import load_workbook
import pymupdf

from maya import D, ROOT, W, check_root, load
from review import BC, L, sources
from coverage import require
from transcription import CORRECTED, REFERENCE, check_statement, compact, page_text
import checks as CK

PRIOR = "2b5cd2ab09c7b96bde08293a11334ce59c1f8236"

# Appendix page, section wording, qualification, and physical policy pages with
# independent Hebrew search anchors. A future classification alone is not evidence.
CURRENT = "נכלל בפעילות שוטפת"
ORDINARY = "ריבית ששולמה במסגרת פעילות שוטפת"
PAYMENTS = "תשלומי ותקבולי ריבית מסווגים במסגרת תזרימי מזומנים מפעילות שוטפת"
POLICIES = {
    121: (52, "לפי המדיניות", "אין סיווג נפרד לריבית שהוונה למלאי", {55: ORDINARY}),
    425: (88, CURRENT, "2ה׳", {93: PAYMENTS}),
    444: (40, CURRENT, "2ד׳", {44: PAYMENTS}),
    486: (66, "לפי הפריט שאליו הוונה", "אין פיצול",
          {69: PAYMENTS + "|תשלומי ריבית שהוונו לנכסים כשירים"}),
    573: (44, CURRENT, "2ו׳", {48: "סווגו עד כה כתזרימי מזומנים מפעילות שוטפת"}),
    1083: (52, "לפי המדיניות", "אין סיווג נפרד לריבית שהוונה למלאי", {54: ORDINARY}),
    1330: (60, "לפי הפריט שאליו הוונה", "כוללות עלויות שהוונו, ללא פיצול",
           {62: ORDINARY, 63: "תשלומי ריבית שהוונו לנכסים כשרים"}),
    1724: (52, "אג״ח והלוואות בפעילות שוטפת", "אין שיוך מפורש",
           {19: "מתשלומי ריבית בגין אגרות חוב", 53: "מתשלומי ריבית בגין אג״ח", 57: "החברה תציג תזרימי מזומנים"}),
    2384: (55, "הסעיף לא צוין", "יישום עתידי", {59: "היא תסווג ריביות ששולמו"}),
    2487: (40, CURRENT, "2ה׳", {44: ORDINARY}),
}

# Only the listed columns are required to carry these specific disclosures.
# Other, independent notes (e.g. a C2 discrepancy) must be preserved.
NOTES = [
    (341, "24", "פעילות מופסקת", "44"), (444, "245", "פעילות מופסקת", "50"),
    (539, "245", "מגזרי", "94"), (573, "24", "התאמה לא מהותית", "42–43"),
    (715, "245", "בהון", "54"), (1068, "13", "(149)", "4(15)"),
    (1068, "24", "יישום למפרע", "66"), (1068, "5", "פעילויות מופסקות", "69"),
    (1083, "24", "במאזן", "41–42"), (1330, "24", "ברווח והפסד", "64"),
    (1618, "245", "מגזרי", "76"), (1722, "3", "(780)", "65"),
    (1974, "24", "מגזרי", "סיווג מחדש"), (2360, "24", "נספח א׳", "190"),
    (2417, "24", "יישום למפרע", "73–74"), (2464, "24", "שינוי יזום", "91–92"),
    (2474, "5", "במאזן", "33"), (2478, "245", "תוויות", "42"),
    (2481, "24", "יישום למפרע", "48–50"), (2481, "5", "הפניה כללית", "48"),
    (2487, "245", "חלויות", "43"), (2503, "5", "מגזר", "69"),
    (2521, "245", "סיווג מחדש", "38"),
]

# Physical pages in the selected consolidated reports. The phrases are deliberately
# short; reading the full note and assigning the mark to a column is a manual check.
COMPARATIVES = {
    341: {44: "סווג מחדש בשל פעילות מופסקת"},
    444: {50: "נתוני ההשוואה תואמו למפרע"},
    573: {42: "התאמה לא מהותית של מספרי השוואה", 43: "מספרי השוואה"},
    715: {54: "ישום למפרע"},
    1068: {60: "יישום למפרע|397|115", 61: "מזומנים בגין נכסים המוחזקים למכירה|149",
           66: "שינוי המדיניות|פעילות מופסקת"},
    1330: {64: "התאמה לא מהותית של מספרי השוואה"},
    2360: {189: "81,785|4,213", 190: "יישום למפרע"},
    2417: {73: "יישמה למפרע"},
    2449: {49: "הוצג מחדש"},
    2464: {83: "שינוי יזום במדיניות חשבונאית|1,190|4,619"},
    2481: {48: "החברה תיאמה|לתקופות של תשעה ושלושה חודשים"},
    2487: {43: "חלויות שוטפות של אגרות החוב"},
    2521: {38: "312,923|144,831"},
}

# Values quoted in the notes: bind each asterisk to its actual column, not
# to the PDF text stream (which can reverse runs of adjacent numbers).
MARKED_VALUES = {
    (573, 42): {2: "26,888", 4: "10,971"},
    (1068, 60): {2: "397", 4: "115"},
    (1068, 61): {1: "(149)", 3: "(149)"},
    (1722, 65): {3: "(12,111)", 4: "755"},
    (2360, 189): {2: "81,785", 4: "4,213"},
    (2464, 83): {2: "(1,190)", 4: "4,619"},
}


def prior(rel):
    return subprocess.check_output(["git", "--no-pager", "-C", str(ROOT), "show", f"{PRIOR}:{rel}"])


def compare_master(master, new):
    previous = load_workbook(BytesIO(prior(L.MASTER_NAME)), read_only=True)
    counts = Counter()
    for idx, (a, b) in enumerate(zip(previous, master, strict=True)):
        for row, (old, now) in enumerate(zip(a.values, b.values, strict=True), 1):
            for col, (x, y) in enumerate(zip(old, now, strict=True), 1):
                if x == y:
                    continue
                allowed = False
                if idx == 0 and f"{now[0]}_{now[3][:2]}" in new:
                    allowed = col == 35 or (col == 31 and now[0] in POLICIES and now[3] == "Q3 2026")
                if idx == 1 and col == 12 and now[2] == "Q3 2026":
                    allowed = ((now[0] in POLICIES and now[5] == "*") or
                               (now[0], now[5]) in {(1039, 2), (1644, 3)})
                if idx == 1 and col == 7 and now[2] == "Q3 2026":
                    key = now[0], now[4], now[5]
                    allowed = key in CORRECTED and y == CORRECTED[key]
                if now[0] == 2522 and ((idx == 0 and col == 31 and now[3] == "Q3 2026") or
                                      (idx == 1 and col == 12 and now[2] == "Q3 2026" and now[5] == "*")):
                    allowed = y == f"{x}; {REFERENCE}"
                if idx == 3 and col == 11 and now[1] == 2396 and "C3" in now[0]:
                    allowed = ("Q3 עמ׳ 37" in y and y.index("(97)") < y.index("(26,628)") <
                               y.index(now[3][:2] + " עמ׳") < y.index("(98)") < y.index("(26,627)"))
                require(allowed and all(v is None or isinstance(v, str) for v in (x, y)),
                        "unexpected Builder 1 difference", b.title, row, col, x, y)
                counts[b.title + "!" + b.cell(row, col).column_letter] += 1
    previous.close()
    require(counts["חסרים והערות!K"] == 4, "2396 C3 attribution")
    require(counts["מיפוי שורות!G"] == 5 * len(CORRECTED), "September source text changes")
    return dict(counts)


def check_pages(src, refs):
    with pymupdf.open(ROOT / src) as doc:
        for p, anchors in refs.items():
            text = page_text(doc[p - 1])
            require(all(compact(a) in text for a in anchors.split("|")), "missing source anchor", src, p)


def check_marks(src, p, values, notes):
    with pymupdf.open(ROOT / src) as doc:
        lines = L.group_lines(L.page_words(doc[p - 1]))
    year_rows = [[w for w in line.words if w.text in ("2025", "2026")] for line in lines]
    header = next(ws for ws in year_rows if [w.text for w in ws] == ["2026", "2025", "2026", "2025", "2025"])
    for col, value in values.items():
        matches = [w for line in lines for w in line.words if w.text.strip("()") == value.strip("()")
                   and min(range(5), key=lambda j: abs(header[j].x0 - w.x0)) == col - 1
                   and any("*" in mark.text and 0 <= w.x0 - mark.x1 < 16 for mark in line.words)]
        require(len(matches) == 1 and value in notes[f"c{col}"], "marked value or period", src, p, col, value)


def check_policy(i, d, src, evidence, company_note):
    page, section, detail, refs = POLICIES[i]
    o = d["outside"][-1]
    note = d["info"]["interest"]["note"]
    require(o["page"] == page and section in o["section"] and detail in note and
            d["verified"]["policy_pages"] == list(refs) and note in company_note, "policy", i)
    require(("הסעיף לא צוין" in note) == (i == 2384), "unstated section", i)
    require(not any(d["items"]["13"]) and not d["info"]["interest"]["presented_in_financing"],
            "interest moved into financing", i)
    check_pages(src, refs)
    require(all(str(p) in o["policy_note"] for p in refs), "missing policy citation", i)
    if i in (121, 1083):
        printed = [11430, 17922, 1954, 6236, 23751]
        require(o["sign_flipped"] and o["values"] == [-v for v in printed] and len(d["outside"]) == 2
                and d["info"]["interest"]["values"] ==
                [a - b for a, b in zip(d["outside"][0]["values"], printed, strict=True)]
                and "מודפס ללא סוגריים" in note, "D3", i)
    if i == 573:
        require(not any(d["info"]["dividend"]["values"]) and
                (d["items"]["11"][0], d["items"]["12"][0]) == (-22891, -12000), "duplicate dividend")
    captions = [page_text(pg) for title, pg in evidence if f"PDF {page}" in title and "הגדלה של פעילות" not in title]
    require(len(captions) == 2 and all(compact(o["section"]) in t and compact(o["policy_note"]) in t
                                       for t in captions), "interest caption", i)


def check(master, data):
    new = sources()
    changes = compare_master(master, new)
    marked = set()
    policies = set()
    source_checks = Counter()
    # A, D, H, I identify the observation; AH, AI, AE are restatement, notes and interest policy.
    master_notes = {(r[0], r[3][:2], r[7], r[8].date().isoformat()): (r[33], r[34], r[30])
                    for r in master.worksheets[0].iter_rows(min_row=2, values_only=True)}
    for i, cols, term, ref in NOTES:
        for c in cols:
            note = data[str(i)]["Q3"]["column_notes"].get("c" + c, "")
            require(term in note and ref in note and "מימון" in note, "missing scoped note", i, c)
    for i, refs in COMPARATIVES.items():
        check_pages(new[f"{i}_Q3"], refs)
    for (i, p), values in MARKED_VALUES.items():
        check_marks(new[f"{i}_Q3"], p, values, data[str(i)]["Q3"]["column_notes"])
    for i in (421, 425, 531, 573, 1330, 1484, 1644, 2360, 2371, 2384, 2417, 2464):
        require("c5" not in data[str(i)]["Q3"]["column_notes"], "interim marks copied to year", i)
    require("429" in data["2574"]["Q1"]["column_notes"]["c1"], "March mark")
    for issuer, n in (("1039", 2), ("1644", 3)):
        line = data[issuer]["Q3"]["lines"][n - 1]
        require(line["raw"][1:] == ["-"] * 4 and line["item"] == 1 and
                not any(s in line["note"] for s in ("ריק", "Q2")), "June rationale reused", issuer)
    with pymupdf.open(ROOT / new["1484_Q3"]) as doc:
        require(re.search(r"-\s*9\s*-", doc[37].get_text()) and
                str(data["1484"]["Q3"]["geometry"]["38"]["printed_page"]) == "9" and
                "38 מתוך 51 (מודפס 9)" in (D / "visual-audit.md").read_text(encoding="utf-8"),
                "1484 printed vs physical page")
    for key, path in new.items():
        issuer, q = key.split("_")
        i = int(issuer)
        d = data[issuer][q]
        ov = load(W / "overrides" / f"{key}.json")
        require(ov.get("column_notes", {}) == d["column_notes"], "stale notes", key)
        require(all(o["section"] != L.SECTION_APPX_UNSTATED or key == "2384_Q3" for o in d["outside"]),
                "missing appendix policy", key)
        folder = ROOT / d["company_folder"]
        book = load_workbook(folder / BC.xlsx_name(issuer))
        sh, mp, _ = book.worksheets
        first = 3 + sum(len(r["columns"]) for quarter, r in data[issuer].items() if quarter < q)
        row = next(c.row for c in sh["B"] if c.value == "הערות")
        for j, c in enumerate(d["columns"], first):
            if c["restated"]:
                marked.add((key, c["key"]))
            flag, ai, ae = master_notes[i, q, c["months"], c["end"]]
            require(flag == ("כן" if c["restated"] else "לא") and
                    ai == sh.cell(row, j).value == (d["column_notes"].get(c["key"]) or None)
                    and ae == (d["info"]["interest"]["note"] or None), "Excel disclosure", key, c["key"])
        with pymupdf.open(folder / BC.pdf_name(issuer)) as pdf:
            evidence = [(title, pdf[p - 1]) for _, title, p in pdf.get_toc() if f"דוח {q} 2026" in title]
            check_statement(key, path, d, ov, evidence, source_checks)
            for p in set(d["cf_pages"]) - set(d["fin_pages"]):
                secs = d["context_sections"].get(str(p))
                require(secs and any(title.endswith(f"PDF {p} – " + " ו".join(secs))
                                     and all(compact(s) in page_text(pg) for s in secs)
                                     for title, pg in evidence), "missing context", key, p)
            if key == "2522_Q3":
                interest = d["info"]["interest"]
                require(interest["values"] == [-17992, -20817, -5811, -6912, -27111] and
                        not interest["presented_in_financing"] and not any(d["items"]["13"]) and
                        sh["P37"].value.endswith("Q3 2026: " + interest["note"]) and
                        mp["C34"].value == CORRECTED[2522, 29, "*"] and REFERENCE in mp["F34"].value,
                        "2522 information-only and citation")
            if i in POLICIES and q == "Q3":
                company_note = sh.cell(row - 2, sh.max_column).value.split("Q3 2026: ")[-1]
                check_policy(i, d, path, evidence, company_note)
                start = next(c.row for c in mp["A"] if d["source_file"] in str(c.value))
                mapping = mp.cell(start + 2 + len(d["lines"]) + len(d["outside"]), 6).value
                require(d["outside"][-1]["policy_note"] in mapping, "issuer mapping citation", i)
                policies.add(i)
            if key == "2392_Q3":
                require(compact("אין שורות נפרדות") in page_text(pdf[7]) and
                        compact("שמחוץ למימון = 0") in page_text(pdf[7]), "S7e 2392")
            if key == "539_Q3":
                require(compact("מופיעות בעמוד 76") in page_text(pdf[10]), "S7e 539")
            if key == "2449_Q3":
                text = page_text(pdf[9])
                require(all(compact(s) in text for s in ("נספח א׳", "התאמות לפעילות שוטפת", "נספח ב׳",
                                                         "שאינה במזומן")), "appendices 2449")
        book.close()
    require(policies == set(POLICIES) and marked == {("2449_Q3", "c2"), ("2449_Q3", "c4")},
            "new policies and marked columns", marked)
    require(source_checks == {"pages": 194, "financing_pages": 86, "supplement_pages": 15,
                              "headers": 420, "year_marked": 82, "year_unmarked": 4, "information_lines": 41,
                              "printed_labels": 828, "visual_labels": 24}, "incomplete source review", source_checks)
    return {"prior": PRIOR, "master_text_differences": changes, "periods_checked": sum(
        len(data[i][q]["columns"]) for i, q in (k.split("_") for k in new)),
        "new_restatement_flags": len(marked), "policy_citations": len(policies),
        "policy_pages": sum(len(v[3]) for v in POLICIES.values()),
        "comparison_pages": sum(map(len, COMPARATIVES.values())),
        "marked_column_anchors": sum(map(len, MARKED_VALUES.values())),
        "transcription": dict(source_checks)}


if __name__ == "__main__":
    check_root()
    print(check(load_workbook(ROOT / L.MASTER_NAME), CK.load_all()))
