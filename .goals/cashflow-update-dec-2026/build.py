"""Offline assembly in the isolated local worktree. Never re-extract accepted records."""
import os
from concurrent.futures import ProcessPoolExecutor
import argparse
import tempfile

from maya import D, W, ROOT, SCRATCH, load, check_root
from review import BC, F, L, R, X, accepted
import build_master as BM
import checks as CK
from amounts import review_identity


def prepare():
    check_root()
    SCRATCH.mkdir(exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = tempfile.tempdir = str(SCRATCH)


def worker(arg):
    i, reports, write_books, write_evidence, recheck = arg
    prepare()
    for key, rel in reports.items():
        if key in accepted():
            raise ValueError(f"refusing to regenerate accepted metadata: {key}")
        q = key.split("_")[1]
        src = ROOT / rel
        ov = F.load_override(i, q)
        if ov.get("verified", {}).get("status") != "verified":
            raise ValueError(f"unreviewed {key}")
        if recheck and not ov.get("manual"):
            raw = X.extract(str(src), i, q, src.parent.name, src.name, pages=ov["cf_pages"])
            old = load(W / "data" / f"{key}.auto.json")
            for field in ("source_file", "cf_pages", "fin_pages", "columns", "units", "lines", "outside"):
                if raw[field] != old[field]:
                    raise ValueError(f"{key} re-extraction changed {field}: review before building")
        record = F.finalize(i, q)
        if review_identity(record) != record["verified"]["review_sha256"]:
            raise ValueError(f"{key} no longer matches the reviewed statement")
    records = BC.load_reports(i)
    if any((rec.get("verified") or {}).get("status") != "verified" for rec in records):
        raise ValueError(("unverified issuer", i))
    directory = ROOT / L.company_folder(i)
    if write_books:
        BC.build_xlsx(i, records, str(directory / BC.xlsx_name(i)), L.load_roles())
    if write_evidence:
        R.build_screenshots(i, records, str(directory / BC.pdf_name(i)))
    return i


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--recheck", action="store_true", help="re-parse new text-based reports and require equality")
    p.add_argument("--reports", nargs="+", help="limit regeneration to specified new reports (e.g. 573_Q3)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--books-only", action="store_true", help="reuse evidence when only workbook notes changed")
    mode.add_argument("--evidence-only", action="store_true", help="only captions changed; leave workbooks alone")
    mode.add_argument("--records-only", action="store_true", help="recheck metadata that has no effect on either output")
    mode.add_argument("--master-only", action="store_true")
    args = p.parse_args()
    prepare()
    from amounts import check
    check()
    new = load(D / "source_additions.json")["sources"]
    if set(new) & set(accepted()) or len(new) != 86:
        raise ValueError("unexpected source overlay")
    if args.reports:
        if args.master_only or not set(args.reports) <= set(new):
            p.error("--reports requires valid new statement keys and cannot be used with --master-only")
        new = {key: path for key, path in new.items() if key in args.reports}
    data = CK.load_all()
    if set(L.load_roles()["sources"]) != {f"{i}_{q}" for i, reports in data.items() for q in reports}:
        raise ValueError("report keys differ from approved source selections")
    ex = CK.explanations()
    for row in CK.run_checks(data):
        if row["status"] != "OK" and not CK.explain(ex, row):
            raise ValueError(("unresolved", row))
    write_books = not (args.evidence_only or args.records_only)
    write_evidence = not (args.books_only or args.records_only)
    if not args.master_only:
        jobs = []
        for i in sorted({k.split("_")[0] for k in new}, key=int):
            jobs.append((i, {k: r for k, r in new.items() if k.startswith(i + "_")},
                         write_books, write_evidence, args.recheck))
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for n, i in enumerate(pool.map(worker, jobs), 1):
                if n % 10 == 0 or n == len(jobs):
                    print("completed issuers:", n, "of", len(jobs), flush=True)
    if write_books:
        print("master (observations, mapping, sources, notes):", BM.build())


if __name__ == "__main__":
    main()
