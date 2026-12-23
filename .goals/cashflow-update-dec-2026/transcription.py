"""Source-side checks for the 86 new statements, run by disclosures.py and audit.py.

Read the selected PDF again. Agreement between an override, its final record and a
workbook is not evidence that a heading, label or page description was printed.
"""
import re

import pymupdf

from amounts import clipped_hash, review_identity
from coverage import require
from maya import ROOT, W, load
from review import L


# Only these issuer / physical page / source row labels may differ in the
# September master from Builder 1. Each must also pass the PDF band test below.
CORRECTED = {
    (121, 52, "*"): "ב) ריבית ששולמה והוונה למלאי:",
    (2487, 40, "*"): "ריבית",
    (2522, 29, "*"): "ריבית ששולמה",
    (2557, 63, 9): "פירעון הלוואות מבעלי מניות וצדדים קשורים (ראה באור 8י' ו 8יא')",
}
REFERENCE = "נספח א׳: ההפניה בעמ׳ 28 ופירוט התשלום בעמ׳ 29"
ACTIVITIES = (L.SECTION_OPERATING, L.SECTION_INVESTING)
NONCASH = "פעילויות שלא במזומן"

# Distinct supplementary blocks on the same page. Check their subjects against
# both the summary tags and the source; the tags themselves are not quotations.
SUPPLEMENTS = {
    ("155_Q3", 128): ("שאוחדה לראשונה",),
    ("434_Q3", 57): ("איחוד חברות בת לראשונה", "מיזוג חברה בת"),
    ("486_Q3", 66): ("מידע נוסף", "פעילות השקעה ומימון"),
    ("823_Q3", 77): ("פעולות שלא במזומן", "מידע נוסף", "מפעילות שוטפת"),
    ("1039_Q3", 55): ("חברה שאוחדה לראשונה",),
    ("1680_Q3", 41): ("צירוף עסקים", "חברה שאוחדה לראשונה"),
    ("1979_Q3", 59): ("יציאה מאיחוד",),
    ("2384_Q3", 55): ("ריבית ומסים במזומן",),
    ("2418_Q3", 52): ("שלא במזומן", "מידע נוסף", "מצירופי עסקים"),
    ("2440_Q3", 55): ("נספח א׳", "חברה בת שאוחדה לראשונה"),
    ("2474_Q3", 38): ("מזומנים שהתקבלו נטו בגין השקעה בליאם",),
    ("2487_Q3", 40): ("מידע נוסף", "שלא במזומן", "לראשונה"),
    ("2488_Q3", 85): ("רכישת חברה מאוחדת לראשונה",),
    ("2503_Q3", 57): ("יציאה מאיחוד",),
    ("2521_Q3", 39): ("מימוש חברה בת לבעל שליטה",),
}


def compact(s):
    return re.sub("[^א-ת0-9]", "", s)


def page_text(page):
    return compact(" ".join(line.text_all() for line in L.group_lines(L.page_words(page))))


def check_header(key, d, rows):
    """The leftmost band is annual. Interim marks can span one, two or four columns."""
    cols = d["columns"]
    require(cols[-1]["months"] == 12 and all(c["months"] < 12 for c in cols[:-1]), "annual order", key)
    if d["mode"] == "manual":
        # 373 and 2574: read visually, not inferred from the absence of PDF text.
        annual_mark, interim_mark = "מבוקר", "בלתי מבוקר"
    else:
        pi = d["page_info"][str(d["header_page"])]
        y0, y1 = pi["header_y"]
        spans = pi["spans"]
        split = (spans[-2][0] + spans[-1][1]) / 2
        if key == "2570_Q1":
            # The comparative heading is offset from its numbers: the two
            # leftmost year centres are 105 and 161 pt; ביום at 158 is interim.
            split = 140

        def band(annual):
            return compact(" ".join(L.join_rtl([w for w in row.words if (w.xc < split) == annual])
                                    for row in rows if y0 <= row.yc <= y1))

        annual = band(True).replace("אלפישח", "")  # separate units row, not part of the period
        interim = band(False).replace("בלתינפרד", "")
        annual_mark = "מבוקר" if "מבוקר" in annual else ""
        heading = re.search("ל?שנהש[הנ]סתיימה.*$", annual)
        require(heading and heading[0] == compact(cols[-1]["header_text"]), "printed annual heading", key, annual)
        # In 1903 one instance of בלתי wraps above מבוקר. Count independently.
        count = interim.count("מבוקר")
        require(count in (0, 1, 2, 4) and count <= len(cols) - 1 and
                count == interim.count("בלתי") + interim.count("לאמבוקר"),
                "ambiguous interim marks", key)
        interim_mark = ("לא מבוקר" if "לאמבוקר" in interim else "בלתי מבוקר") if count else ""
        for c in cols[:-1]:
            require(all(token in interim for token in re.findall("[א-ת]+|[0-9]+", c["header_text"])),
                    "interim heading", key, c["key"])
    for c in cols:
        mark = annual_mark if c["months"] == 12 else interim_mark
        words = re.findall(r"(?:בלתי |לא )?מבוקר", c["header_text"])
        require(c["audit"] == mark and words == ([mark] if mark else []), "audit vs print", key, c["key"])
    return bool(annual_mark)


def glyphs(page):
    """Keep physical glyph centres: stream order can spell פירעון as יפרעון."""
    raw = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    for block in raw["blocks"]:
        for line in block.get("lines", ()):
            if abs(line["dir"][1]) > .05:
                continue
            for span in line["spans"]:
                for ch in span["chars"]:
                    c = ch["c"]
                    if c.strip():
                        x0, y0, x1, y1 = ch["bbox"]
                        yield ((y0 + y1) / 2, (x0 + x1) / 2, "נ" if c in L.NUN_GLYPHS else c)


def tight(s):
    # Mirrored parenthesis glyphs differ across PDFs; retain both positions.
    return re.sub(r"[\s\u200e\u200f]", "", s).translate(str.maketrans("–׳״)", "-'\"("))


def check_band(key, d, row, chars):
    p = row["page"]
    edge = d["page_info"][str(p)]["label_right_limit"]
    if "n" in row:
        # The first three have a separate note-number gutter. In 2384 p.55
        # the dash after ואחרים belongs to the description, not the amount.
        edge = {"573_Q3": 335, "1903_Q3": 385, "2440_Q3": 450, "2384_Q3": 321}.get(key, edge)
    _, top, _, bottom = row["bbox"]
    parts = []
    for y, x, c in chars:
        if x > edge and top <= y < bottom:
            if not parts or y - parts[-1][0] > 3:
                parts.append((y, []))
            parts[-1][1].append((x, c))
    printed = tight("".join(c for _, part in parts for x, c in sorted(part, reverse=True)))
    printed = re.sub(r"[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*", lambda m: m[0][::-1], printed)
    label = row["text"]
    if "info" in row and key in ("434_Q3", "573_Q3", "1330_Q3"):
        # These quotations include the immediately preceding payment heading;
        # the complete, ordered quote is checked separately against the page.
        label = label.rsplit(":", 1)[-1]
    require(printed and tight(label) == printed, "printed label band", key, p, row.get("n", "*"), printed)


def check_context(key, d, p, rows):
    """Only main statement sections count as operating/investing, not appendix references."""
    fp, = d["fin_pages"]
    tags = d["context_sections"].get(str(p), [])
    if d["mode"] == "manual":
        expected = list(ACTIVITIES) if p == d["cf_pages"][0] else []
    else:
        first = d["lines"][0]["bbox"][1]
        before = compact(" ".join(r.text_all() for r in rows if p < fp or (p == fp and r.yc < first)))
        expected = [tag for tag in ACTIVITIES if compact(tag) in before]
    require([s for s in tags if s in ACTIVITIES] == expected, "cash sections", key, p, expected, tags)
    if key == "2522_Q3" and p == 29:
        require("לפי עמ׳ 28" in " ".join(tags), "2522 appendix heading is on the previous page")
    if p == fp:
        after = compact(" ".join(r.text_all() for r in rows if r.yc > d["lines"][-1]["bbox"][3]))
        # 421 describes a noncash land asset against construction obligations under מידע אחר.
        noncash = key == "373_Q3" or bool(re.search(
            "במזומן|שאינ[ןה]כרוכ|כנגדהתחייבויותלמתןשירותיבניה", after))
        require((NONCASH in tags) == noncash, "post-financing noncash context", key, p)
    if (key, p) in SUPPLEMENTS:
        source = compact(" ".join(r.text_all() for r in rows))
        for term in SUPPLEMENTS[key, p]:
            require(compact(term) in source and term in " ".join(tags), "supplement", key, p, term)


def check_information(key, d, o, texts, evidence):
    p = o["page"]
    if d["mode"] != "manual":
        require(compact(o["text"]) in texts[p], "unprinted or reordered quotation", key, p)
    if key == "2522_Q3":
        bridge = compact("64,385 (110,886) 30,809 (34,065) (83,184)")
        require(compact("התאמות הדרושות להצגת תזרימי מזומנים מפעילות שוטפת (נספח א׳)") in texts[28]
                and bridge in texts[28] and bridge in texts[29]
                and compact("מזומנים ששולמו והתקבלו במהלך השנה עבור: ריבית ששולמה") in texts[29]
                and o["policy_note"] == REFERENCE and REFERENCE in d["info"]["interest"]["note"],
                "2522 appendix cross-reference")
    if key == "2487_Q3":
        require(compact("נספח א׳ – מידע נוסף על תזרימי המזומנים") in texts[40] and
                compact("מזומנים ששולמו במהלך התקופה ריבית") in texts[40] and
                "מזומנים ששולמו במהלך התקופה" in o["policy_note"], "2487 payment heading")
    captions = [page_text(pg) for title, pg in evidence if f"PDF {p}" in title and "הגדלה של פעילות" not in title]
    needle = compact(o["text"] + L.star_section(o))
    require(len(captions) == 2 and all(needle in cap for cap in captions), "information captions", key, p)
    if key in ("2487_Q3", "2522_Q3"):
        require("מודגשבאדום" + needle in captions[0] and "מחוץלפעילותהמימון" + needle in captions[1],
                "context inserted into literal caption", key)


def check_statement(key, rel, d, ov, evidence, counts):
    require(d["verified"] == ov["verified"] and review_identity(d) == d["verified"]["review_sha256"],
            "stale transcription review", key)
    require(d["outside"] == ov.get("outside", []), "stale information label or note", key)
    contexts = ov.get("context_sections")
    if contexts is None:
        contexts = load(W / "data" / f"{key}.auto.json")["context_sections"]
    require(d["context_sections"] == contexts and set(contexts) <= set(map(str, d["cf_pages"]))
            and d["header_page"] in d["cf_pages"],
            "stale page context", key)
    manual = d["mode"] == "manual"
    require(manual == (key in ("373_Q3", "2574_Q3")), "unexpected scan", key)
    for c in d["columns"]:
        original = ov["columns"][int(c["key"][1:]) - 1] if manual else ov["columns"][c["key"]]
        require(all(c[k] == original[k] for k in ("header_text", "audit")), "stale header", key, c["key"])
    with pymupdf.open(ROOT / rel) as doc:
        texts = {}
        for p in d["cf_pages"]:
            page = doc[p - 1]
            rows = L.group_lines(L.page_words(page))
            texts[p] = compact(" ".join(r.text_all() for r in rows))
            if p == d["header_page"]:
                if manual:
                    require(not rows and clipped_hash(doc, p, d["geometry"][str(p)]["hdr_box"]) ==
                            d["verified"]["header_rgb_sha256"][str(p)], "scan header pixels", key)
                marked = check_header(key, d, rows)
                counts["year_marked" if marked else "year_unmarked"] += 1
                counts["headers"] += len(d["columns"])
            check_context(key, d, p, rows)
            counts["pages"] += 1
            counts["financing_pages"] += int(p in d["fin_pages"])
            counts["supplement_pages"] += int((key, p) in SUPPLEMENTS)
            labels = [r for r in d["lines"] + d["outside"] if r["page"] == p]
            if labels and not manual:
                chars = sorted(glyphs(page))
                for r in labels:
                    check_band(key, d, r, chars)
            counts["visual_labels" if manual else "printed_labels"] += len(labels)
        for o in d["outside"]:
            check_information(key, d, o, texts, evidence)
            counts["information_lines"] += 1
