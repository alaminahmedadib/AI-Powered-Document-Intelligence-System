"""Measured evaluation on a labeled dataset.

  python -m eval.evaluate                      # generates the synthetic dataset, runs the pipeline, writes the report
  python -m eval.evaluate --dataset my_dir     # your own data: my_dir/labels.json in the same format
Uses the real pipeline (OCR + extraction + validation). If ANTHROPIC_API_KEY is set the LLM is used,
otherwise the rule-based extractor is measured (the report states which)."""
import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

from app.config import settings
from app.extraction.llm import llm_available
from app.parsing import norm_key
from app.pipeline_core import analyze_file
from app.processing.types import ProcessingError
from app.validation import dup_key, find_duplicate_issues
from eval import synth

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


def field_ok(f, pred, truth):
    if truth is None:
        return pred is None
    if pred is None:
        return False
    if f in ("subtotal", "tax", "total"):
        return abs(float(pred) - float(truth)) <= 0.01
    if f in ("invoice_date", "currency"):
        return pred == truth
    return norm_key(pred) == norm_key(truth)


def item_key(it):
    return (norm_key(it.get("description")), round(float(it.get("quantity") or 0), 2), round(float(it.get("amount") or 0), 2))


def match(preds, truths):
    """Pair predictions with truths by invoice number (falls back to order)."""
    by = {norm_key(p.get("invoice_number")): p for p in preds if p.get("invoice_number")}
    out = []
    for i, t in enumerate(truths):
        p = by.get(norm_key(t["invoice_number"]))
        if p is None and i < len(preds) and not by:
            p = preds[i]
        out.append((p, t))
    return out


def pct(a, b):
    return round(100 * a / b, 1) if b else None


def run(dataset, out_md, out_json):
    labels = json.loads((Path(dataset) / "labels.json").read_text())
    per_file, times = {}, defaultdict(list)
    field_hits, field_tot = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int))
    item_tp = item_fp = item_fn = 0
    all_fields_ok = n_inv = n_inv_found = 0
    ok_files = failed_files = crashed = expected_fail_ok = expected_fail_total = 0
    code_tp = code_total = clean_fp = clean_total = 0
    seen_dup = {}
    t_all = time.perf_counter()
    for name, lab in sorted(labels.items()):
        path = Path(dataset) / name
        t0 = time.perf_counter()
        try:
            res = analyze_file(path)
            status = "ok"
        except ProcessingError as e:
            res, status = None, f"failed: {e}"
        except Exception as e:
            res, status, crashed = None, f"CRASH: {type(e).__name__}: {e}", crashed + 1
        ms = (time.perf_counter() - t0) * 1000
        kind = lab["kind"]
        if lab["expect_failure"]:
            expected_fail_total += 1
            expected_fail_ok += status.startswith("failed")
            per_file[name] = {"status": status, "ms": round(ms)}
            continue
        times[kind].append(ms)
        if res is None:
            failed_files += 1
            per_file[name] = {"status": status, "ms": round(ms)}
            continue
        ok_files += 1
        codes = set()
        for inv in res.invoices:
            codes |= {i["code"] for i in inv["issues"]}
            k = dup_key(inv)                       # cross-document duplicate (pdf<->excel) simulation
            if k and k in seen_dup:
                dups = find_duplicate_issues(inv, [seen_dup[k]])
                codes |= {i["code"] for i in dups}
                inv["issues"].extend(dups)
            elif k:
                seen_dup[k] = {"filename": name, "invoice_number": inv["invoice_number"], "total": inv["total"]}
        pairs = match(res.invoices, lab["invoices"])
        file_all = True
        for p, t in pairs:
            n_inv += 1
            if p is None:
                file_all = False
                item_fn += len(t["line_items"])
                for f in FIELDS:
                    field_tot[kind][f] += 1
                continue
            n_inv_found += 1
            inv_ok = True
            for f in FIELDS:
                field_tot[kind][f] += 1
                good = field_ok(f, p.get(f), t.get(f))
                field_hits[kind][f] += good
                inv_ok &= good
            pk, tk = [item_key(i) for i in p["line_items"]], [item_key(i) for i in t["line_items"]]
            tp = sum(1 for k in tk if k in pk)
            item_tp, item_fp, item_fn = item_tp + tp, item_fp + len(pk) - tp, item_fn + len(tk) - tp
            all_fields_ok += inv_ok
            file_all &= inv_ok
        extra = max(0, len(res.invoices) - len(lab["invoices"]))
        want = set(lab["expected_codes"])
        if want:
            code_total += len(want)
            code_tp += len(want & codes)
        else:
            clean_total += 1
            clean_fp += any(i["severity"] == "error" for inv in res.invoices for i in inv["issues"])
        per_file[name] = {"status": status, "ms": round(ms), "method": res.method, "all_correct": file_all,
                          "extra_invoices": extra, "expected_codes": sorted(want), "got_codes": sorted(codes)}
    wall = time.perf_counter() - t_all
    n_real = sum(1 for l in labels.values() if not l["expect_failure"])
    allt = [x for v in times.values() for x in v]
    prec = item_tp / (item_tp + item_fp) if item_tp + item_fp else 0
    rec = item_tp / (item_tp + item_fn) if item_tp + item_fn else 0
    summary = {
        "extractor": f"LLM ({settings.anthropic_model}) + rule fallback" if llm_available() else "rule-based (no LLM key set)",
        "files_total": len(labels), "valid_files": n_real,
        "document_success_rate_pct": pct(ok_files, n_real), "document_failure_rate_pct": pct(failed_files, n_real),
        "unhandled_crashes": crashed,
        "corrupt_files_rejected_gracefully": f"{expected_fail_ok}/{expected_fail_total}",
        "invoices_expected": n_inv, "invoices_found_pct": pct(n_inv_found, n_inv),
        "invoice_fully_correct_pct": pct(all_fields_ok, n_inv),
        "line_item_precision_pct": round(100 * prec, 1), "line_item_recall_pct": round(100 * rec, 1),
        "line_item_f1_pct": round(100 * 2 * prec * rec / (prec + rec), 1) if prec + rec else 0,
        "validation_error_detection_pct": pct(code_tp, code_total),
        "clean_docs_flagged_for_review_pct": pct(clean_fp, clean_total),
        "time_ms_mean": round(statistics.mean(allt)) if allt else None,
        "time_ms_median": round(statistics.median(allt)) if allt else None,
        "time_ms_p95": round(sorted(allt)[int(0.95 * (len(allt) - 1))]) if allt else None,
        "total_wall_s": round(wall, 1)}
    by_kind = {k: {f: pct(field_hits[k][f], field_tot[k][f]) for f in FIELDS} for k in field_tot}
    overall = {f: pct(sum(field_hits[k][f] for k in field_tot), sum(field_tot[k][f] for k in field_tot)) for f in FIELDS}
    time_by_kind = {k: {"n": len(v), "mean_ms": round(statistics.mean(v)), "max_ms": round(max(v))} for k, v in times.items()}
    json.dump({"summary": summary, "field_accuracy_overall": overall, "field_accuracy_by_kind": by_kind,
               "time_by_kind": time_by_kind, "files": per_file}, open(out_json, "w"), indent=1)
    write_report(out_md, summary, overall, by_kind, time_by_kind, per_file)
    return summary


def write_report(path, s, overall, by_kind, tk, files):
    L = ["# Evaluation report (generated by `python -m eval.evaluate`)", "",
         f"Extractor under test: **{s['extractor']}**", "",
         "## Summary", "", "| Metric | Value |", "|---|---|"]
    L += [f"| {k.replace('_', ' ')} | {v} |" for k, v in s.items() if k != "extractor"]
    L += ["", "## Field accuracy (%, exact match; numbers ±0.01)", "", "| Field | Overall | " +
          " | ".join(by_kind) + " |", "|---|---|" + "---|" * len(by_kind)]
    for f in FIELDS:
        L.append(f"| {f} | {overall[f]} | " + " | ".join(str(by_kind[k][f]) for k in by_kind) + " |")
    L += ["", "## Processing time by file type", "", "| Type | Files | Mean ms | Max ms |", "|---|---|---|---|"]
    L += [f"| {k} | {v['n']} | {v['mean_ms']} | {v['max_ms']} |" for k, v in tk.items()]
    bad = {n: f for n, f in files.items() if not f.get("all_correct", True) or not f["status"] == "ok"}
    L += ["", "## Files with errors or failures", "", "| File | Status | Detail |", "|---|---|---|"]
    for n, f in bad.items():
        detail = f"expected {f.get('expected_codes')} got {f.get('got_codes')}" if "got_codes" in f else ""
        L.append(f"| {n} | {f['status'][:90]} | {detail} |")
    L += ["", "> Dataset: synthetic labeled invoices (digital PDF, scanned/noisy/rotated PNG/JPG/TIFF, XLSX, CSV, "
          "plus corrupted files). Re-run on your real labeled documents for production-grade numbers."]
    Path(path).write_text("\n".join(L))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="eval/dataset")
    ap.add_argument("--report", default="../docs/EVALUATION_REPORT.md")
    ap.add_argument("--json", default="eval/results.json")
    a = ap.parse_args()
    if not (Path(a.dataset) / "labels.json").exists():
        synth.build_dataset(a.dataset)
    print(json.dumps(run(a.dataset, a.report, a.json), indent=1))
