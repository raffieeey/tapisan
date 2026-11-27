#!/usr/bin/env python3
"""Score PERSON detection on the synthetic Malaysian names corpus.

    python bench/run_names.py [--corpus PATH] [--overlap] [--json] [--min-recall R]

Only ``PERSON`` spans are scored. A prediction of any other entity type is
ignored in positive cases, but any ``PERSON`` prediction in a negative case
counts as a false positive.

Default matching is exact: entity type, start and end must all match, which is
the same rule the Malaysian challenge uses. ``--overlap`` accepts a prediction
that overlaps the gold span, which is the looser rule used by ``bench/run.py``.

Exit code is 1 when ``--min-recall`` is given and overall recall falls below it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

CORPUS = ROOT / "tests/corpus/names/names.jsonl"
NEGATIVE_PREFIX = "negative-"


def load(path: Path) -> list[dict]:
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(json.loads(line))
    return cases


def predict(cases: list[dict]) -> list[set[tuple[str, int, int]]]:
    from tapisan.analyzer import AnalyzerEngine

    engine = AnalyzerEngine(["MY"], score_threshold=0.5)
    predictions = []
    for case in cases:
        spans = {(s.entity_type, s.start, s.end) for s in engine.analyze(case["text"], country="MY")
                 if s.entity_type == "PERSON"}
        predictions.append(spans)
    return predictions


def gold(case: dict) -> set[tuple[str, int, int]]:
    return {(s["entity_type"], s["start"], s["end"]) for s in case["spans"] if s["entity_type"] == "PERSON"}


def match(gold_spans: set, pred_spans: set, overlap: bool) -> tuple[int, int, int]:
    if not overlap:
        return len(gold_spans & pred_spans), len(pred_spans - gold_spans), len(gold_spans - pred_spans)
    matched_gold, matched_pred = set(), set()
    for g in gold_spans:
        for p in pred_spans:
            if p[0] == g[0] and p[1] < g[2] and g[1] < p[2]:
                matched_gold.add(g)
                matched_pred.add(p)
                break
    return len(matched_gold), len(pred_spans - matched_pred), len(gold_spans - matched_gold)


def prf(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--overlap", action="store_true", help="accept overlapping spans instead of exact matches")
    parser.add_argument("--json", action="store_true", help="print machine-readable results")
    parser.add_argument("--min-recall", type=float, default=None)
    args = parser.parse_args()

    cases = load(args.corpus)
    predictions = predict(cases)

    groups: dict[str, dict] = {}
    totals = {"tp": 0, "fp": 0, "fn": 0, "negatives": 0, "negative_fp": 0}
    for case, pred in zip(cases, predictions):
        group = case["group"]
        row = groups.setdefault(group, {"tp": 0, "fp": 0, "fn": 0, "cases": 0, "negatives": 0, "negative_fp": 0})
        row["cases"] += 1
        if group.startswith(NEGATIVE_PREFIX):
            row["negatives"] += 1
            totals["negatives"] += 1
            if pred:
                row["negative_fp"] += 1
                totals["negative_fp"] += 1
                totals["fp"] += 1
                row["fp"] += 1
            continue
        tp, fp, fn = match(gold(case), pred, args.overlap)
        row["tp"] += tp
        row["fp"] += fp
        row["fn"] += fn
        totals["tp"] += tp
        totals["fp"] += fp
        totals["fn"] += fn

    results = {}
    for group, row in groups.items():
        entry = {"cases": row["cases"]}
        entry.update(prf(row["tp"], row["fp"], row["fn"]))
        if row["negatives"]:
            entry["negatives"] = row["negatives"]
            entry["negative_fp"] = row["negative_fp"]
            entry["negative_fp_rate"] = row["negative_fp"] / row["negatives"]
            entry["false_positive_rate"] = entry["negative_fp_rate"]
        results[group] = entry

    overall = prf(totals["tp"], totals["fp"], totals["fn"])
    overall["negatives"] = totals["negatives"]
    overall["negative_fp"] = totals["negative_fp"]
    overall["negative_fp_rate"] = totals["negative_fp"] / totals["negatives"] if totals["negatives"] else 0.0
    overall["cases"] = len(cases)

    if args.json:
        print(json.dumps({"overall": overall, "groups": results}, indent=2))
    else:
        print(f"matching: {'overlap' if args.overlap else 'exact'} | corpus: {args.corpus}")
        print(f"{'group':22} {'cases':>6} {'tp':>5} {'fp':>5} {'fn':>5} {'prec':>7} {'rec':>7} {'f1':>7}")
        for group in sorted(results):
            r = results[group]
            print(f"{group:22} {r['cases']:>6} {r['tp']:>5} {r['fp']:>5} {r['fn']:>5} "
                  f"{r['precision']:>7.3f} {r['recall']:>7.3f} {r['f1']:>7.3f}")
        print(f"\n{'overall':22} {overall['cases']:>6} {overall['tp']:>5} {overall['fp']:>5} {overall['fn']:>5} "
              f"{overall['precision']:>7.3f} {overall['recall']:>7.3f} {overall['f1']:>7.3f}")
        print(f"negative cases: {overall['negatives']}, false positives: {overall['negative_fp']} "
              f"({overall['negative_fp_rate']:.1%})")

    if args.min_recall is not None and overall["recall"] < args.min_recall:
        print(f"\nFAIL: recall {overall['recall']:.4f} is below --min-recall {args.min_recall}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
