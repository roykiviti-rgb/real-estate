"""Israel-local public MAYA financial filing register. No browser state or private input.

Run with -B. A complete query with zero hits and a failed request are distinct.
The first pass caches progress under .scratch. A subsequent pass resumes it;
use --refresh to recheck the register, not as a substitute for a source review.
"""
import argparse
import csv
import hashlib
import json
import re
import time
from datetime import datetime, date
from pathlib import Path

import pymupdf
import requests
from lxml import html

D = Path(__file__).resolve().parent
ROOT = D.parents[1]
G = D.parent / "financing-cashflow-breakdown-2026"
W = G / "work"
SCRATCH = D / ".scratch"
MAYA = "https://maya.tase.co.il"
FILES = "https://mayafiles.tase.co.il/"
FINANCE = "/api/v1/reports/finance"
CUTOFF = date(2026, 12, 21)
PERIODS = {"Q1": "31/03/2026", "Q2": "30/06/2026", "Q3": "30/09/2026", "Annual": "31/12/2026"}


def load(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def save(p, data):
    p.parent.mkdir(exist_ok=True, parents=True)
    tmp = p.with_suffix(".new")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(p)


def check_root():
    if not (ROOT / ".git").is_file() or not (D / "goal.md").is_file():
        raise RuntimeError("Use the isolated worktree only")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def baseline():
    with (G / "baseline_files_sha256.csv").open(encoding="utf-8-sig", newline="") as stream:
        return {row["relative_path"]: (int(row["bytes"]), row["sha256"]) for row in csv.DictReader(stream)}


def folders():
    return {int(p.split(" - ")[0]): p.split("\\")[0] for p in baseline()}


def get(session, url, payload=None, kind="json"):
    """Read-only searches via the public web site's own query format; fail closed."""
    time.sleep(1.6 if url.startswith(MAYA + "/") else .45)
    for attempt in range(3):
        try:
            res = session.request("GET" if payload is None else "POST", url, json=payload,
                                  timeout=(15, 110), allow_redirects=False)
            if res.status_code >= 500 and attempt < 2:
                time.sleep(4 * (attempt + 1))
                continue
            if res.status_code != 200 or kind not in res.headers.get("Content-Type", "").lower():
                raise ValueError((url, res.status_code, res.headers.get("Content-Type")))
            return res.json() if kind == "json" else res.content
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 2:
                raise
            time.sleep(4 * (attempt + 1))


def public_session():
    session = requests.Session()
    get(session, MAYA + "/he/reports/finance", kind="html")
    session.headers.update({"X-Maya-With": "B", "Referer": MAYA + "/he/reports/finance",
                            "Accept": "application/json, text/plain, */*"})
    return session


def query(s, issuer, period):
    rows = []
    page = 1
    while True:
        params = {"pageSize": 30, "pageNumber": page, "by": "company", "companyId": issuer,
                  "period": period, "fromYear": 2026, "toYear": 2026}
        hits = get(s, MAYA + FINANCE, params)
        if not isinstance(hits, list) or len(hits) > params["pageSize"]:
            raise ValueError(("not a finance response", params))
        for hit in hits:
            if (hit["year"], hit["companyId"]) != (2026, issuer) or any(hit["id"] == r["id"] for r in rows):
                raise ValueError(("unexpected/duplicate filing", params, hit["id"]))
            rows.append({k: hit[k] for k in ("id", "publishDate", "companyId", "companyName", "period", "year")})
        if len(hits) < params["pageSize"]:
            break
        page += 1
    return {"pages": page, "hits": rows}


def form(raw):
    tree = html.fromstring(raw.decode("cp1255", errors="replace"))
    def field(xpath):
        return " ".join(" ".join(node.itertext()) for node in tree.xpath(xpath)).strip()
    return {
        "reference": field('//*[@id="HeaderProofValue"]'),
        "subject": field('//*[@fieldalias="FormSubject"]'),
        "period_end": field('//*[@fieldalias="InterimFinancialStatementsForPeriodEndingOn"]'),
        "restated_comparative": field('//*[@fieldalias="RestatementComparative"]'),
        "small_corporation": field('//*[@fieldalias="IsSmallCorporation"]'),
        "corrects": field('//*[@id="changeProof"]'),
    }


def download(s, url, target, expected=None):
    """No overwrite of any source, including previously downloaded reports."""
    if not target.exists():
        if expected:
            raise ValueError(("missing accepted source", target.name))
        blob = get(s, url, kind="pdf")
        if not blob.startswith(b"%PDF-"):
            raise ValueError(("bad signature", url))
        with pymupdf.open(stream=blob, filetype="pdf") as doc:
            if not doc.page_count or doc.needs_pass or doc.is_repaired:
                raise ValueError(("invalid PDF", url))
        with target.open("xb") as f:
            f.write(blob)
    size, sha = target.stat().st_size, digest(target)
    if expected and (size, sha) != expected:
        raise ValueError(("changed accepted source", target.name))
    with pymupdf.open(target) as doc:
        return {"path": str(target.relative_to(ROOT)), "sha256": sha, "bytes": size, "pages": len(doc)}


def baseline_name(base, iss, tag, rid, suffix):
    # The issuer name and its punctuation can differ from the folder name (2429).
    names = [p for p in base if p.startswith(f"{iss} - ") and
             p.endswith(f"_2026_{tag}_{rid}{suffix}.pdf")]
    if len(names) > 1:
        raise ValueError(("non-unique source", names))
    return names[0] if names else None


def details(s, fs, rid, iss, tag, folder, base):
    path = f"/api/v1/reports/{rid}"
    obj = get(s, MAYA + path)
    out = {k: obj[k] for k in ("id", "reporterId", "publishDate", "title", "formId")}
    out["correctives"] = [{k: c[k] for k in ("id", "publishDate", "title", "formId")}
                          for c in obj["correctives"] or []]
    if obj["id"] != rid or date.fromisoformat(obj["publishDate"][:10]) > CUTOFF:
        raise ValueError(("invalid filing", rid))
    out.update(url=f"{MAYA}/he/reports/{rid}", metadata=MAYA + path, files=[])
    for a in obj["attachments"] or []:
        if a["translated"]:
            continue
        link = a["url"]
        if a["fileType"] == "htm":
            if not re.fullmatch(rf"rhtm/\d+-\d+/H{rid}\.htm", link, re.I):
                raise ValueError(("unexpected form link", link))
            out["form_url"] = FILES + link
            out.update(form(get(fs, FILES + link, kind="html")))
        elif a["fileType"].startswith("pdf"):
            m = re.fullmatch(rf"rpdf/\d+-\d+/P{rid}-(\d\d)\.pdf", link, re.I)
            if not m:
                raise ValueError(("unexpected file link", link))
            info = {"name": a["fileName"], "url": FILES + link}
            if obj["reporterId"] == iss:
                nn = "" if m[1] == "00" else "-" + m[1]
                name = f"{iss}_{folder.split(' - ', 1)[1]}_2026_{tag}_{rid}{nn}.pdf"
                target = ROOT / (baseline_name(base, iss, tag, rid, nn) or str(Path(folder) / name))
                info.update(download(fs, info["url"], target, base.get(str(target.relative_to(ROOT)))))
            out["files"].append(info)
    return out


def prospectuses():
    # Final IPO filings (not drafts or offer terms). Some include the previously
    # unpublished March statements, absent from the quarterly register.
    ids = {1969: [1744045, 1749498], 2557: [1745117], 2559: [1744960], 2567: [1744222],
           2570: [1744706, 1752266], 2574: [1745130]}
    target = D / "prospectuses.json"
    items = load(target) if target.exists() else {}
    with public_session() as s, requests.Session() as fs:
        for iss, rids in ids.items():
            for rid in rids:
                if str(rid) in items:
                    continue
                info = details(s, fs, rid, iss, "Q1", folders()[iss], baseline())
                if info["reporterId"] != iss or info["formId"] not in ("ת012", "ת017"):
                    raise ValueError(("not a prospectus", rid))
                items[str(rid)] = info
                print(iss, rid, info.get("reference"), [(f["pages"], f["name"]) for f in info["files"]], flush=True)
                save(target, items)


def linked():
    """Acro's own Q3 report was published inside Israel Canada's PDF after the merger.

    Keep one immutable copy per issuer directory, same hash and physical page numbers.
    Do not attribute Acro's flows to the publisher, or vice versa.
    """
    reg = load(D / "register.json" if (D / "register.json").exists() else SCRATCH / "register.json")
    rec = reg["reports"]["1784312"]
    descriptor = rec["files"][0]
    source = ROOT / descriptor["path"]
    if (rec["reporterId"] != 434 or rec["period_end"] != PERIODS["Q3"] or
            digest(source) != descriptor["sha256"]):
        raise ValueError("unexpected parent report")
    with pymupdf.open(source) as doc:
        for n in [176, 178, 188, 189]:
            if "קבוצתאקרו" not in "".join(doc[n - 1].get_text().split()):
                raise ValueError(("issuer title changed", n))
    folder = folders()[2360]
    target = ROOT / folder / f"2360_{folder.split(' - ', 1)[1]}_2026_Q3_1784312.pdf"
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(source.read_bytes())
    if digest(target) != descriptor["sha256"]:
        raise ValueError("linked PDF differs from filed document")
    notices = []
    with public_session() as s:
        for rid in [1778565, 1778580, 1778632]:
            doc = get(s, f"{MAYA}/api/v1/reports/{rid}")
            if doc["reporterId"] != 2360 or doc["publishDate"][:10] > CUTOFF.isoformat():
                raise ValueError(("unexpected issuer/date", rid))
            notices.append(dict(url=f"{MAYA}/he/reports/{rid}", id=rid, title=doc["title"],
                                publishDate=doc["publishDate"], reporterId=doc["reporterId"]))
    save(D / "linked.json", dict(issuer=2360, publisher=434, report=1784312, notices=notices,
                                path=str(target.relative_to(ROOT)), sha256=digest(target), pages=[188, 189]))


def announcements():
    """Second public listing, not restricted to MAYA's Finance tab.

    Keep only IDs, dates and form codes for relevant references. In particular
    the five IPOs and the merger cannot be reconciled via the finance tab alone.
    """
    cache = SCRATCH / "announcements.json"
    url = MAYA + "/api/v1/reports/companies"
    fixed = dict(fromDate="2026-04-01", toDate=CUTOFF.isoformat(), limit=30)
    out = load(cache) if cache.exists() else dict(url=url, query=fixed, issuers={})
    forms = {"ת930", "ת939", "ת950", "ת012", "ת017"}
    subject = re.compile(r"דוח(?:ות)? (?:רבעו|כספי|חצי|לרבעון)|(?:הצגה|סיווג) מחדש|"
                         r"דיווח חצי|תיקון (?:לדוח|דוח|נתו)|financial report", re.I)
    missing = [111, 584, 673, 1331, 1703, 1969, 2557, 2567, 2570, 2574, 2360, 2559]
    with public_session() as s:
        for iss in missing + sorted(set(folders()) - set(missing)):
            key = str(iss)
            if key in out["issuers"]:
                continue
            hits, total, offset, seen = [], None, 0, set()
            while total is None or offset < total:
                time.sleep(1.8)
                res = s.post(url, json=dict(fixed, offset=offset, companyId=iss),
                             timeout=(15, 50), allow_redirects=False)
                res.raise_for_status()
                rows = res.json()
                count = int(res.headers["x-total-count"])
                if total is None:
                    total = count
                if total != count or len(rows) != min(fixed["limit"], total - offset):
                    raise ValueError((iss, "incomplete listing", total, offset, count, len(rows)))
                for r in rows:
                    if r["id"] in seen or not (fixed["fromDate"] <= r["publishDate"][:10] <= fixed["toDate"]):
                        raise ValueError((iss, "date or pagination mismatch", r["id"]))
                    seen.add(r["id"])
                    if r["reporterId"] != iss:
                        continue
                    if (r["formId"] in forms or subject.search(r["title"] or "")
                            or r["id"] in {1778565, 1778580, 1778632}):
                        hits.append({k: r[k] for k in ("id", "formId", "publishDate")})
                offset += len(rows)
            out["issuers"][key] = dict(total=total, references=hits)
            save(cache, out)
            if len(out["issuers"]) % 10 == 0:
                print("issuer histories", len(out["issuers"]), flush=True)
    save(D / "announcements.json", out)


def supplementary():
    """Resolve off-index reporting forms and possible financial amendments to public titles.

    Do not collect notices about officers, holdings, remuneration etc. or keep their text.
    """
    feed = load(D / "announcements.json")
    known = set(load(D / "register.json")["reports"]) | set(load(D / "prospectuses.json"))
    cache = SCRATCH / "supplementary.json"
    out = load(cache) if cache.exists() else {}
    with public_session() as s:
        for i, timeline in feed["issuers"].items():
            for ref in timeline["references"]:
                key = str(ref["id"])
                if (key in out or key in known or
                        ref["formId"] not in ("ת930", "ת939", "ת950", "ת935", "ת121", "ת150", "ת012", "ת017")):
                    continue
                rec = get(s, MAYA + f"/api/v1/reports/{key}")
                if rec["reporterId"] != int(i) or rec["publishDate"] != ref["publishDate"]:
                    raise ValueError(("wrong issuer", i, key))
                info = dict(issuer=int(i), **ref, url=MAYA + "/he/reports/" + key)
                title = rec["title"] or ""
                if (ref["formId"] != "ת121" or re.search(r"דוח(?:ות)? (?:כספי|רבעו|חצי|לרבעון)|הצגה מחדש", title)):
                    info["title"] = title
                out[key] = info
                save(cache, out)
    # The Best IPO was the original of the already corrected Q1. It may
    # have been archived after the initial run of this cross-check.
    save(D / "supplementary.json", {k: v for k, v in out.items() if k not in known})


def run(mode, refresh=False):
    check_root()
    if mode == "prospectuses":
        return prospectuses()
    if mode == "linked":
        return linked()
    if mode == "announcements":
        return announcements()
    if mode == "supplementary":
        return supplementary()
    dirs = folders()
    base = baseline()
    cache = SCRATCH / "register.json"
    if cache.exists():
        register = load(cache)
    else:
        register = {"cutoff_il": CUTOFF.isoformat(), "checked": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "finance": MAYA + FINANCE, "issuers": {}, "reports": {}}
    for old in register["reports"].values():
        old["correctives"] = [{k: c[k] for k in ("id", "publishDate", "title", "formId")}
                              for c in old["correctives"] or []]
        for f in old["files"]:
            if "path" in f and f["path"] not in base:
                m = re.search(r"_2026_(Q[1-3])_(\d+)(-\d+)?\.pdf$", f["path"])
                alias = baseline_name(base, old["reporterId"], m[1], m[2], m[3] or "") if m else None
                if alias:
                    if base[alias] != (f["bytes"], f["sha256"]) or digest(ROOT / alias) != f["sha256"]:
                        raise ValueError(("different bytes for previously filed ID", alias))
                    f["path"] = alias
    with public_session() as s, requests.Session() as fs:
        for i, (iss, folder) in enumerate(sorted(dirs.items()), 1):
            entry = register["issuers"].setdefault(str(iss), {})
            for p, tag in enumerate(PERIODS, 1):
                if mode != "details" and (refresh or tag not in entry):
                    entry[tag] = query(s, iss, p)
                    save(cache, register)
                if mode == "index":
                    continue
                for hit in entry[tag]["hits"]:
                    if date.fromisoformat(hit["publishDate"][:10]) > CUTOFF:
                        continue
                    key = str(hit["id"])
                    if refresh or key not in register["reports"]:
                        info = details(s, fs, hit["id"], iss, tag, folder, base)
                        if info["publishDate"] != hit["publishDate"]:
                            raise ValueError(("publication date conflict", key))
                        register["reports"][key] = info
                        save(cache, register)
            print(i, iss, {tag: [h["id"] for h in rec["hits"]] for tag, rec in entry.items()}, flush=True)
    if mode != "index":
        save(D / "register.json", register)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=("index", "details", "all", "prospectuses", "linked", "announcements", "supplementary"),
                     nargs="+")
    cli.add_argument("--refresh", action="store_true")
    args = cli.parse_args()
    for mode in args.mode:
        run(mode, args.refresh)
