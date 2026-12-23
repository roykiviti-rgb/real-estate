"""Offline integrity gate and exact before/after ledger. Run after checks.py and validate.py.

Check all sheets and all image bytes, not just the output dimensions. The default is
read-only: --record is used when preparing the reviewed audit ledgers.
"""
import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path
import subprocess
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter as letter
import pymupdf

from maya import D, ROOT, baseline, check_root, digest, load
from review import BC, L, R, IPO
from coverage import require
import disclosures
import checks as CK


BASE = "31ca7b2fc64a5be4635d6432139124ba8425f13c"
NEW = load(D / "source_additions.json")["sources"]
PRIMARY = "כן"
NO = "לא"


def base_bytes(rel):
    return subprocess.check_output(["git", "--no-pager", "-C", str(ROOT), "show", BASE + ":" + Path(rel).as_posix()])


def workbook(path, master=False):
    with ZipFile(path) as z:
        require(z.testzip() is None, "ZIP error", path.name)
        require(not any(s.startswith(("xl/externalLinks/", "xl/vba")) for s in z.namelist()),
                "active content", path.name)
    book = load_workbook(path)
    for sheet in book:
        require(sheet.sheet_view.rightToLeft and sheet.sheet_state == "visible", "RTL", path.name, sheet.title)
        for cell in sheet._cells.values():
            require(cell.data_type != "e" and not (cell.data_type == "f" and master), "error or unexpected formula",
                    path.name, sheet.title, cell.coordinate)
    return book


def check_master(new, summary, changes):
    original = base_bytes(L.MASTER_NAME)
    require(hashlib.sha256(original).hexdigest() == load(D / "reconciliation.json")["master_sha256"], "base master")
    old = load_workbook(io.BytesIO(original), read_only=True)
    require(old.sheetnames == new.sheetnames and len(new.sheetnames) == 5, "master structure")
    for idx, (width, n) in enumerate(zip((36, 12, 11, 11), (1068, 10372, 285, None))):
        sh = new.worksheets[idx]
        require(sh.freeze_panes == "A2" and sh.auto_filter.ref == f"A1:{letter(width)}{sh.max_row}",
                "master filter", sh.title)
        require(sh.max_column == width and (n is None or sh.max_row == n + 1), "table bounds", sh.title)
        require(next(old.worksheets[idx].values) == next(sh.values), "table headings", sh.title)
    old_data, old_map, old_index, old_issues = [list(s.values)[1:] for s in old.worksheets[:4]]
    data, mapping, index, issues = [list(s.values)[1:] for s in new.worksheets[:4]]
    rows = {(r[0], r[3], r[7], r[8]): r for r in data}
    require(len(rows) == len(data), "duplicate period")
    primary = defaultdict(list)
    for number, r in enumerate(data, 2):
        require(all(type(r[j]) in (float, int) for j in (*range(12, 30), 31)), "non-numeric", number)
        require(all(new.worksheets[0].cell(number, j + 1).number_format == BC.NUMFMT
                    for j in (*range(12, 30), 31)), "amount format", number)
        require(new.worksheets[0].cell(number, 9).is_date and r[9] in (PRIMARY, NO), "date/flag", number)
        end = r[8].date().isoformat()
        expected = L.period_label(r[7], end, r[33] == PRIMARY, r[7] == 3 and r[8].month in (6, 9))
        require(r[6] == expected, "T2", number)
        primary[r[0], r[7], end].append((r[3], r[9]))
        require((ROOT / r[2] / r[4]).is_file() and (ROOT / r[35]).is_file(), "relative paths", number)
    for pk, values in primary.items():
        require([q for q, flag in values if flag == PRIMARY] == [max(q for q, _ in values)], "primary", pk)
    for r in old_data:
        key = r[0], r[3], r[7], r[8]
        now = rows[key]
        for j, (before, after) in enumerate(zip(r, now)):
            if before == after:
                continue
            if j == 9:
                require(r[3] == "Q2 2026" and r[7] == 12 and before == PRIMARY and after == NO, "T1 diff", key)
                why = "נוספה עמודת שנה בדוח ספטמבר"
            elif j == 34:
                require(str(r[0]) in IPO and r[3] == "Q2 2026" and
                        before.replace(L.MISSING_Q1_TEXT, "").strip() == (after or ""), "note diff", key)
                why = "הושלם דוח מרץ מתוך תשקיף"
            else:
                raise ValueError(("historical observation changed", key, j, before, after))
            changes.append([r[0], r[3], r[6], letter(j + 1), before, after, why])
    require(not Counter(old_map) - Counter(mapping), "historical mapping difference")
    require(not Counter(old_index) - Counter(index), "historical index difference")
    historic = [r for r in old_issues if r[0] in {"חריגה בדוח המקור", "החלטת מקור", "בדיקה לא אפס"}]
    require(not Counter(historic) - Counter(issues), "historical decisions lost")
    require(not any(r[0] == "דוח חסר" for r in issues), "obsolete missing-report decisions")
    require(len({(r[1], r[3]) for r in issues if r[0] == "דיווח חצי שנתי"}) == 10, "half-year list")
    require(len(primary) == 906 and Counter(r[3] for r in changes) == {"J": 81, "AI": 25}, "revision counts")
    summary.update(dict(observations=len(data), primary=len(primary), mapping=len(mapping), index=len(index),
                        issues=len(issues), prior_observations=len(old_data), prior_mapping=len(old_map),
                        prior_index=len(old_index), historical_financial_changes=0,
                        metadata_changes=dict(Counter(r[3] for r in changes)),
                        new_observations=len(data) - len(old_data), new_mapping=len(mapping) - len(old_map)))
    old.close()
    return issues, {r[0]: r for r in index}


def label_for(ln):
    it = ln["item"]
    if ln.get("period_specific"):
        return "/".join(map(str, sorted(set(ln["resolved"]))))
    return {"net_nci": "6/14", "net_bonds": "3/8", "net_loans": "4/7", "other": "—", "text": None,
            "subtotal": "סיכום ביניים", "total": "="}.get(it, it)


def check_company(i, reps, folder, master_index):
    path = ROOT / folder / BC.xlsx_name(i)
    book = workbook(path)
    sh, mapping, src = book.worksheets
    header = next(r for r in range(1, 20) if sh.cell(r, 2).value == "סעיף")
    require(sh.freeze_panes == f"C{header + 1}" and book.calculation.fullCalcOnLoad, "frozen header/recalc", i)
    expected = {k: row for k, row in master_index.items() if row[1] == int(i)}
    listed = set()
    for row in list(src.values)[3:]:
        rel = str(Path(folder) / row[0])
        require(rel not in listed and rel in expected and (ROOT / rel).is_file(), "source path", rel)
        listed.add(rel)
        require(row[1:] == expected[rel][3:], "issuer/master index mismatch", i, rel)
        require(row[3] == L.load_roles()["files"][rel]["pages"], "source pages", rel)
    require(listed == set(expected), "source list", i)
    if i in IPO:
        require(not any("אינו קיים" in str(cell.value) for cell in sh._cells.values()), "missing Q1", i)
    period_col, top = 3, 3
    for d in reps:
        n = len(d["columns"])
        for k, c in enumerate(d["columns"]):
            j = period_col + k
            meta = [c["label_full"], d["source_file"], L.page_range_text(d["fin_pages"]), c["header_text"],
                    c["months"], BC.iso_to_date(c["end"]), PRIMARY if c["restated"] else NO, d["units"]["units_text"]]
            require([sh.cell(header + y, j).value for y in range(8)] == meta, "issuer header", i, j)
            require(sh.cell(header + 5, j).is_date, "date type", i, j)
        period_col += n
        require(d["source_file"] in mapping.cell(top, 1).value and
                [mapping.cell(top + 1, 7 + k).value for k in range(n)] == [c["label"] for c in d["columns"]],
                "mapping header", i, top)
        first = top + 2
        sums = [defaultdict(int) for _ in range(n)]
        for row, ln in enumerate(d["lines"], first):
            observed = [mapping.cell(row, k).value for k in (1, 2, 3, 4, 6)]
            require(observed == [ln["n"], ln["page"], ln["text"], label_for(ln), ln["note"] or None],
                    "mapping fields", i, row, observed)
            for k in range(n):
                cell = mapping.cell(row, 7 + k)
                v = cell.value
                require(v == ln["values"][k] and cell.number_format == BC.NUMFMT, "mapping amount/format", i, row, k)
                resolved = ln["resolved"][k]
                if ln["item"] in ("net_nci", "net_loans", "net_bonds"):
                    opts = {"net_nci": (6, 14), "net_loans": (4, 7), "net_bonds": (3, 8)}
                    require(resolved == opts[ln["item"]][int(v < 0)], "net sign", i, row, k)
                elif not ln.get("period_specific"):
                    require(ln["item"] == resolved, "item identity", i, row, k)
                else:
                    require((i, d["quarter"], ln["n"]) == ("1622", "Q3", 12) and
                            resolved == (4 if d["columns"][k]["end"].startswith("2026") else 5),
                            "Extell tenor", i, row, k)
                if resolved not in ("text", "subtotal"):
                    sums[k][str(resolved)] += v
        last = first + len(d["lines"]) - 1
        for k, group in enumerate(sums):
            for item in CK.KEYS[:-2]:
                require(group[item] == CK.col_values(d, k)[item], "mapping sum", i, item, k)
            col = letter(7 + k)
            rng, vals = f"D{first}:D{last}", f"{col}{first}:{col}{last}"
            expected_f = f'=SUMPRODUCT(({rng}<>"=")*({rng}<>"סיכום ביניים")*({vals}))-SUMPRODUCT(({rng}="=")*({vals}))'
            require(mapping.cell(last + 1, 7 + k).value == expected_f, "mapping formula range", i, top, k)
        for row, o in enumerate(d["outside"], last + 2):
            require([mapping.cell(row, j).value for j in range(1, 7 + n)] ==
                    ["*", o["page"], o["text"], "לידיעה", L.OUTSIDE_TAG, L.star_mapping_note(o)] + o["values"],
                    "information mapping", i, row)
        for name in ("interest", "dividend"):
            for k in range(n):
                require(sum(o["values"][k] for o in d["outside"] if o["info"] == name)
                        == d["info"][name]["values"][k], "outside double count", i, name, k)
        top = last + 3 + max(1, len(d["outside"]))
    require(mapping.max_row == top - 2 and sh.max_column == period_col, "issuer table extent", i)
    count = sum(cell.data_type == "f" for ws in book for cell in ws._cells.values())
    require(count == 2 * (period_col - 3), "unexpected formula count", i, count)
    return count


def image_sha(doc, pg):
    refs = pg.get_images()
    require(len(refs) == 1, "embedded image count", doc.name, pg.number)
    return hashlib.sha256(doc.extract_image(refs[0][0])["image"]).hexdigest()


def check_pdf(i, reps, folder, stats, visual):
    file = Path(folder) / BC.pdf_name(i)
    with pymupdf.open(stream=base_bytes(file), filetype="pdf") as old, pymupdf.open(ROOT / file) as pdf:
        toc = pdf.get_toc()
        require(not pdf.is_repaired and len(toc) == len(pdf) and
                [entry[2] for entry in toc] == list(range(1, len(pdf) + 1)), "evidence TOC", i)
        require("טיוטה" not in toc[0][1] and pdf[0].get_text().strip(), "cover", i)
        stats["covers"] += 1
        cursor = 1
        for d in reps:
            q = d["quarter"]
            key = f"{i}_{q}"
            titles = [(name, idx - 1) for _, name, idx in toc if f"דוח {q} 2026" in name]
            stars = sorted({o["page"] for o in d["outside"]})
            layout = ([("full", p) for p in d["fin_pages"]] + [("detail", d["fin_pages"][0])] +
                      [("star", p) for p in stars] + [("context", p) for p in d["cf_pages"] if p not in d["fin_pages"]])
            require([k for _, k in titles] == list(range(cursor, cursor + len(layout))), "page order", key)
            hashes = []
            with pymupdf.open(ROOT / folder / d["source_file"]) as src:
                require(len(src) == d["page_count"], "source length", key)
                for (title, pos), (kind, p) in zip(titles, layout):
                    pg = pdf[pos]
                    require(f"PDF {p}" in title and d["report_id"] in pg.get_text(), "page and filing citation", key, pos)
                    require(all(b[0] >= -0.1 and b[1] >= -0.1 and b[2] <= pg.rect.width + 0.1
                                and b[3] <= pg.rect.height + 0.1 for b in pg.get_text("blocks")), "overflow", key, pos)
                    hashes.append(image_sha(pdf, pg))
                    img = pg.get_images()[0]
                    if kind in ("full", "context"):
                        dpi = 150 if kind == "full" else 120
                        rect = src[p - 1].rect
                        require(abs(img[2] - rect.width * dpi / 72) <= 1.1 and
                                abs(img[3] - rect.height * dpi / 72) <= 1.1, "source DPI", key, pos)
                    require(img[8] == ("DCTDecode" if kind == "context" else "FlateDecode"), "image format", key, pos)
                    stats[kind] += 1
            if key in NEW:
                v = d["verified"]
                require(hashes == v["images_sha256"], "final images differ from reviewed panels", key)
                stats["new_images"] += len(hashes)
                visual.append([i, d["report_label"], d["report_id"], d["source_file"], L.page_range_text(d["cf_pages"]),
                               L.page_range_text(d["fin_pages"]), L.page_range_text(stars),
                               f"{cursor + 1}–{cursor + len(layout)}", *v["panels"], len(hashes), d["units"]["units_text"],
                               "|".join(str(x) for x in d["total"]), "|".join(str(x) for x in d["check"]),
                               v["source_sha256"], v["review_sha256"]])
            else:
                old_images = [image_sha(old, old[k - 1]) for _, title, k in old.get_toc() if f"דוח {q} 2026" in title]
                require(hashes == old_images, "old image changed", key)
                stats["old_images"] += len(hashes)
            cursor += len(layout)
        require(cursor == len(pdf), "stray page", i)


def run(record):
    check_root()
    require((R.DPI_PAGE, R.DPI_ZOOM, R.DPI_CTX) == (150, 220, 120), "render settings")
    sources = L.source_files()
    for rel, (size, sha) in sources.items():
        p = ROOT / rel
        require(p.stat().st_size == size and digest(p) == sha, "source changed", rel)
    summary = {"base": BASE, "source_sha256_verified": len(sources),
               "baseline_hashes": len(baseline()), "new_source_paths": len(sources) - len(baseline()),
               "new_statements": len(NEW)}
    master = workbook(ROOT / L.MASTER_NAME, master=True)
    changes, visual, stats = [], [], Counter()
    issues, index = check_master(master, summary, changes)
    require(set(index) == set(sources), "source inventory")
    data = CK.load_all()
    require(len(data) == 86 and sum(map(len, data.values())) == 248, "report count")
    summary["disclosure_review"] = disclosures.check(master, data)
    formulas = 0
    for i in sorted(data, key=int):
        reps = [data[i][q] for q in sorted(data[i])]
        folder = L.company_folder(i)
        formulas += check_company(i, reps, folder, index)
        check_pdf(i, reps, folder, stats, visual)
    expected = Counter((r[1], r[3], r[4], r[5], r[6], r[7], r[8], r[10]) for r in issues
                       if str(r[0]).startswith("בדיקה C"))
    ex = CK.explanations()
    results = CK.run_checks(data)
    exceptions = []
    wanted = Counter()
    for r in results:
        if r["status"] == "OK":
            continue
        reason = CK.explain(ex, r)
        require(reason and r["verified"], "unexplained", r)
        keys = [r["issuer"] + "_" + q for q in r["report"].split() if q in L.QUARTERS]
        scope = "new" if set(keys) & set(NEW) else "baseline"
        vals = (int(r["issuer"]), r["report"], r["period"], CK.key_label(r["key"]),
                r["expected"], r["actual"], r["diff"], reason)
        wanted[vals] += 1
        exceptions.append([scope, r["check"], *vals])
    require(expected == wanted, "issue register does not match comparisons", list((wanted - expected).items())[:2])
    summary.update(master_sha256=digest(ROOT / L.MASTER_NAME), issuer_workbooks=len(data), live_formulas=formulas,
                   images=dict(stats), comparisons=CK.summary(results),
                   differences_by_scope=dict(Counter(r[0] + "/" + r[1] for r in exceptions)), unexplained=0)
    rows = {
        "history_diff.csv": [["issuer", "report", "period", "column", "before", "after", "reason"], *changes],
        "exceptions.csv": [["scope", "check", "issuer", "report", "period", "item", "expected", "actual",
                            "diff", "reason"], *exceptions],
        "visual_index.csv": [["issuer", "report", "report_id", "file", "cf_pages", "fin_pages", "outside_pages",
                              "evidence_pages", "detail_panel", "context_panel", "images", "units", "totals_rtl",
                              "check_rtl", "source_sha256", "review_sha256"], *visual]
    }
    for name, records in rows.items():
        stream = io.StringIO()
        csv.writer(stream, lineterminator="\n").writerows(records)
        if record:
            (D / name).write_text(stream.getvalue(), encoding="utf-8-sig", newline="\n")
        else:
            require((D / name).read_text(encoding="utf-8-sig") == stream.getvalue(), "stale audit record", name)
    if record:
        (D / "results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8", newline="\n")
    else:
        require(load(D / "results.json") == summary, "results have changed")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--record", action="store_true")
    run(cli.parse_args().record)
