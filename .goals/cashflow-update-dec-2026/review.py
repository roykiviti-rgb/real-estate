"""Source-level review aids. These do not set a verification flag or change a baseline record.

extract: invoke the statement engine on new PDFs only, using reviewed page choices.
proof:   assemble review panels from the actual evidence images; no transcription or OCR.
"""
import argparse
import io
import re
import sys

from PIL import Image, ImageDraw, ImageFont
import pymupdf

from maya import D, W, ROOT, SCRATCH, load, check_root

sys.path.insert(0, str(W))
import fcf_extract as X
import fcf_lib as L
import fcf_render as R
import build_company as BC
import finalize_report as F


IPO = {
    # Latest full filed prospectus; physical pages of interim consolidated CF, not annual or solo.
    "1969": ("1749498-01", [454, 455], [472, 473]),
    "2557": ("1745117", [577, 578], [593, 594]),
    "2567": ("1744222", [456, 457], [465]),
    "2570": ("1752266-01", [490, 491], [503, 504]),
    "2574": ("1745130", [431], []),
}


def accepted():
    return load(W / "roles.json")["sources"]


def sources():
    return load(D / "source_additions.json")["sources"]


def extract(key, rel, refresh=False):
    if key in accepted():
        raise ValueError(f"Refuse to regenerate accepted report {key}")
    path = ROOT / rel
    i, q = key.split("_")
    out = W / "data" / f"{key}.auto.json"
    if out.exists() and not refresh and load(out)["source_file"] == path.name:
        return
    override = F.load_override(i, q)
    if override.get("manual"):
        print(key, "manual entry: no source text layer")
        return
    pages = override.get("cf_pages")
    if q == "Q1" and i in IPO:
        pages = IPO[i][1]
    if key == "2360_Q3":
        pages = load(D / "linked.json")["pages"]
    raw = X.extract(str(path), i, q, path.parent.name, path.name, pages=pages)
    raw.pop("scans", None)
    if raw.get("error"):
        print(key, raw["error"], raw.get("log"))
        raw.update(issuer=i, quarter=q, company_folder=path.parent.name, source_file=path.name)
    L.save_json(raw, out)
    print(key, raw.get("cf_pages"), [c["months"] for c in raw.get("columns", [])],
          len(raw.get("lines", [])), len(raw.get("outside", [])),
          "; ".join(x for x in raw.get("flags", []) if "C1" in x or "בחר" in x or "מאוחד" in x), flush=True)


def review_panel(key, kind, draft):
    issuer, q = key.split("_")
    data = load(W / "data" / f"{key}.json")
    path = (SCRATCH / f"{key}.pdf") if draft else ROOT / data["company_folder"] / BC.pdf_name(issuer)
    if draft:
        R.build_screenshots(issuer, [data], str(path), draft=True)
    detail = kind == "zoom"
    width = 925 if detail else 490
    with pymupdf.open(path) as book:
        images = []
        indexes = [p - 1 for _, title, p in book.get_toc() if f"דוח {q} 2026" in title]
        n = len(data["fin_pages"])
        stars = len({x["page"] for x in data["outside"]})
        if len(indexes) != len(data["cf_pages"]) + 1 + stars:
            raise ValueError((key, indexes, book.get_toc()))
        for j, p in enumerate(indexes):
            zoom = n <= j < n + 1 + stars
            if detail and not zoom:
                continue
            if detail:
                xref = book[p].get_images()[0][0]
                im = Image.open(io.BytesIO(book.extract_image(xref)["image"])).convert("RGB")
                im.thumbnail((width - 4, 1500), Image.Resampling.LANCZOS)
            else:
                # Every captioned source/context page and crop, including framing and captions.
                pix = book[p].get_pixmap(dpi=54, alpha=False)
                im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                im.thumbnail((width // 2 - 2, 324), Image.Resampling.LANCZOS)
            images.append(im)
    items = [str(t["item"]) for t in data["lines"]]
    lines = [f"{key}  / {data['report_id']}   p.{data['cf_pages']}    fin {data['fin_pages']}"]
    if detail:
        lines += ["items: " + " ".join(items), "total: " + "    ".join(map(str, data["total"]))]
        for row in data["outside"]:
            lines.append(f"* p.{row['page']} {row['info']}: " + "    ".join(map(str, row["values"])))
    groups = [[im] for im in images] if detail else [images[j:j + 2] for j in range(0, len(images), 2)]
    height = sum(max(im.height for im in group) + 3 for group in groups) + 21 * len(lines) + 4
    panel = Image.new("RGB", (width, height), "#e6edf5")
    draw = ImageDraw.Draw(panel)
    font = ImageFont.truetype("arialbd.ttf", 17 if detail else 15)
    for j, text in enumerate(lines):
        draw.text((5, 1 + 21 * j), text, font=font, fill="#172f58")
    y = len(lines) * 21
    for group in groups:
        for j, im in enumerate(group):
            panel.paste(im, (2 + j * (width // 2), y))
        y += max(im.height for im in group) + 3
    return panel


def proof(keys, tag, kind, draft):
    SCRATCH.mkdir(exist_ok=True)
    panels = [review_panel(k, kind, draft) for k in keys]
    columns = [[] for _ in range(min(len(panels), 2 if kind == "zoom" else 4))]
    for panel in panels:
        slot = min(columns, key=lambda col: sum(im.height for im in col))
        slot.append(panel)
    w = panels[0].width + 5
    out = Image.new("RGB", (w * len(columns), max(sum(p.height + 5 for p in c) for c in columns)), "#6d7c91")
    for i, column in enumerate(columns):
        y = 0
        for panel in column:
            out.paste(panel, (i * w, y))
            y += panel.height + 5
    outfile = SCRATCH / f"{kind}_{tag}.png"
    out.save(outfile)
    print(outfile.name, out.size, keys)


def panels():
    # Reconstruct the reviewed groupings from the final, combined issuer PDFs.
    groups = {}
    for key in sources():
        record = load(W / "data" / f"{key}.json")
        for panel in record["verified"]["panels"]:
            groups.setdefault(panel, []).append(key)
    for panel, keys in sorted(groups.items()):
        proof(keys, panel, "zoom" if panel.startswith("a") else "pages", False)


if __name__ == "__main__":
    check_root()
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("extract", "zoom", "pages", "panels"))
    p.add_argument("keys", nargs="*")
    p.add_argument("--tag", default="panel")
    p.add_argument("--draft", action="store_true")
    p.add_argument("--refresh", action="store_true")
    args = p.parse_args()
    src = sources()
    if args.action == "panels":
        panels()
    elif args.action == "extract":
        for key in args.keys or list(src):
            extract(key, src[key], args.refresh)
    elif not args.keys or not re.fullmatch(r"[A-Za-z0-9_]+", args.tag):
        p.error("Specify report keys and a simple tag")
    else:
        proof(args.keys, args.tag, args.action, args.draft)
