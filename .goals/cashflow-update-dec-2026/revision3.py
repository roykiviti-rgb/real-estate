"""Read-only delta and regression tests for Builder 3. Run alongside audit.py.

Feed the *actual previous* labels, headings and context into the PDF checks.
This avoids testing only that duplicated transcriptions or review digests agree.
"""
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import load_workbook
import pymupdf

from audit import image_sha
from coverage import require
from maya import ROOT, W, check_root, load
from review import BC, L, sources
from transcription import check_band, check_context, check_header, glyphs


PRIOR = "5984a7999b5f9fd4c966e551f9e3b6757f7c3cba"
BOOKS = {
    "121": ([], ["C52"]), "1532": (["O13"], []), "1680": (["O13"], []),
    "2483": (["O13"], []), "2487": (["P37"], ["C39", "F39"]),
    "2522": (["P37"], ["C34", "F34"]), "2557": (["P26"], ["C46"]),
}
CAPTIONS = {
    "121": [17, 19], "434": [1, 19], "486": [1, 13], "823": [1, 16],
    "1680": [1, 16], "2418": [1, 16], "2487": [1, 12, 13], "2522": [1, 14, 15],
}


def git(*args):
    return subprocess.check_output(["git", "--no-pager", "-C", str(ROOT), *args])


def previous(rel):
    return git("show", PRIOR + ":" + rel.as_posix())


def regression(check, before, after, label):
    """Require a pass against the corrected source field and a failure against its predecessor."""
    check(after)
    try:
        check(before)
    except ValueError:
        return
    raise ValueError(("regression not detected", label))


def check_record(key, rel, counts):
    old = json.loads(previous(rel))
    d = load(ROOT / rel)
    # Remove *only* reviewed differences from a copy in memory before comparing
    # the entire remaining record, including the signs, item choices and flags.
    with pymupdf.open(ROOT / sources()[key]) as doc:
        def lines(p):
            return L.group_lines(L.page_words(doc[p - 1]))

        for p in d["cf_pages"]:
            if old["context_sections"].get(str(p)) != d["context_sections"].get(str(p)):
                regression(lambda rec: check_context(key, rec, p, lines(p)), old, d, (key, p))
                counts["context_pages"] += 1
        old["context_sections"] = d["context_sections"]
        if key in ("531_Q3", "771_Q3", "1532_Q3", "1680_Q3", "2483_Q3"):
            regression(lambda rec: check_header(key, rec, lines(rec["header_page"])), old, d, key)
            field = "audit" if key in ("531_Q3", "771_Q3") else "header_text"
            old["columns"][-1][field] = d["columns"][-1][field]
            counts[field] += 1
        if key in ("121_Q3", "2487_Q3", "2522_Q3", "2557_Q3"):
            group, idx = ("lines", 8) if key == "2557_Q3" else ("outside", -1)
            first, final = old[group][idx], d[group][idx]
            chars = sorted(glyphs(doc[final["page"] - 1]))
            regression(lambda row: check_band(key, d, row, chars), first, final, key)
            first["text"] = final["text"]
            counts["labels"] += 1
            if key in ("2487_Q3", "2522_Q3"):
                first["policy_note"] = final["policy_note"]
                old["info"]["interest"]["note"] = d["info"]["interest"]["note"]
    if old["verified"]["review_sha256"] != d["verified"]["review_sha256"]:
        counts["review_digests"] += 1
        old["verified"]["review_sha256"] = d["verified"]["review_sha256"]
    require(old == d, "other statement changes", key)


def check_book(rel, cells, counts):
    before = load_workbook(BytesIO(previous(rel)), read_only=True)
    after = load_workbook(ROOT / rel, read_only=True)
    require(before.sheetnames == after.sheetnames, "sheets", rel)
    formulas = 0
    for i, (left, right) in enumerate(zip(before, after, strict=True)):
        changed = set()
        for prev, cur in zip(left, right, strict=True):
            for a, b in zip(prev, cur, strict=True):
                formulas += int(b.data_type == "f")
                if (a.data_type, a.value) != (b.data_type, b.value):
                    require(a.data_type == b.data_type == "s", "non-text change", rel, b.coordinate)
                    changed.add(b.coordinate)
        require(changed == set(cells[i] if i < len(cells) else []), "cell changes", rel, left.title, changed)
        counts["master_cells" if rel.name == L.MASTER_NAME else "company_cells"] += len(changed)
    before.close()
    after.close()
    with ZipFile(ROOT / rel) as archive:
        xml_count = sum(len(ElementTree.fromstring(archive.read(name)).findall(".//{*}f"))
                        for name in archive.namelist() if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"))
    require(xml_count == formulas == (0 if rel.name == L.MASTER_NAME else 26), "real formulas", rel)
    counts["unchanged_formulas"] += formulas


def check_evidence(rel, pages, counts):
    with pymupdf.open(stream=previous(rel), filetype="pdf") as old, pymupdf.open(ROOT / rel) as pdf:
        changed = []
        for n, (a, b) in enumerate(zip(old, pdf, strict=True), 1):
            if n > 1:
                require(image_sha(old, a) == image_sha(pdf, b), "changed image", rel, n)
                counts["unchanged_images"] += 1
            if a.get_text() == b.get_text():
                continue
            changed.append(n)
            counts["covers" if n == 1 else "captions"] += 1
            if n > 1:
                image, = b.get_image_rects(b.get_images()[0][0])
                text_bottom = max(t[3] for t in b.get_text("blocks") if t[1] < b.rect.height - 36)
                require(text_bottom < image.y0, "caption overlaps image", rel, n)
        require(changed == pages, "unexpected PDF changes", rel, changed)


def run():
    check_root()
    counts = Counter()
    work = W.relative_to(ROOT)
    diff = git("diff", "--name-only", "-z", PRIOR, "--", work.as_posix(), "*.xlsx", "*.pdf")
    paths = {Path(p) for p in diff.decode().split("\0") if p}
    records = {p.stem for p in paths if p.parent == work / "data"}
    require(len(records) == 39 and records <= sources().keys(), "historical or raw records", records)
    for key in sorted(records):
        paths.remove(work / "overrides" / (key + ".json"))
        rel = work / "data" / (key + ".json")
        paths.remove(rel)
        check_record(key, rel, counts)
    master = Path(L.MASTER_NAME)
    paths.remove(master)
    notes = ["AE" + str(n + j) for n in (909, 974) for j in range(5)]
    mapping = [c + str(n + j) for n in (193, 8902, 9502, 9850)
               for c in ("GL" if n in (8902, 9502) else "G") for j in range(5)]
    check_book(master, (notes, mapping), counts)
    for issuer, cells in BOOKS.items():
        rel = Path(L.company_folder(issuer)) / BC.xlsx_name(issuer)
        paths.remove(rel)
        check_book(rel, cells, counts)
    for issuer, pages in CAPTIONS.items():
        rel = Path(L.company_folder(issuer)) / BC.pdf_name(issuer)
        paths.remove(rel)
        check_evidence(rel, pages, counts)
    require(not paths, "unexpected source, workbook, pipeline or PDF changes", paths)
    require(counts["context_pages"] == 34 and counts["review_digests"] == 9, "transcription scope", counts)
    print(PRIOR, dict(counts))


if __name__ == "__main__":
    run()
