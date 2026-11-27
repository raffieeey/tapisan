#!/usr/bin/env python3
"""Span-level benchmark for TAPISAN.

Each corpus case carries ``spans``: ``[entity_type, literal]`` pairs.  A
prediction is a true positive only when it has the same entity type **and**
overlaps the gold literal's character range.  Matching on type alone could
score 100% while pointing at the wrong text.

    python bench/run.py [--corpus PATH] [--min-f1 0.95] [--json] [--verbose]

Exit code is non-zero when F1 falls below ``--min-f1`` so CI fails on a
regression instead of printing a green report over a broken detector.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tapisan.analyzer import AnalyzerEngine  # noqa: E402

CORPUS = ROOT / "tests" / "corpus" / "seed.jsonl"


def load(path: Path) -> list[dict]:
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            cases.append(json.loads(line))
    return cases


def gold_spans(case: dict) -> list[tuple[str, int, int]]:
    text = case["text"]
    out: list[tuple[str, int, int]] = []
    for entity_type, literal in case.get("spans", []):
        start = text.find(literal)
        if start < 0:
            raise ValueError(f"{case['id']}: gold literal {literal!r} not found in text")
        out.append((entity_type, start, start + len(literal)))
    return out


def evaluate(cases: list[dict], countries: str | None = None) -> dict:
    engines: dict[str, AnalyzerEngine] = {}
    tp = fp = fn = 0
    rows = []
    for case in cases:
        country = countries or case.get("countries", "MY")
        engine = engines.setdefault(country, AnalyzerEngine([country], score_threshold=0.5))
        predicted = engine.analyze(case["text"])
        gold = gold_spans(case)
        matched: set[int] = set()
        case_tp = case_fp = 0
        for span in predicted:
            hit = None
            for index, (entity_type, start, end) in enumerate(gold):
                if index in matched:
                    continue
                if entity_type == span.entity_type and span.start < end and start < span.end:
                    hit = index
                    break
            if hit is None:
                case_fp += 1
            else:
                matched.add(hit)
                case_tp += 1
        case_fn = len(gold) - len(matched)
        tp += case_tp
        fp += case_fp
        fn += case_fn
        rows.append(
            {
                "id": case["id"],
                "predicted": [s.entity_type for s in predicted],
                "gold": [g[0] for g in gold],
                "tp": case_tp,
                "fp": case_fp,
                "fn": case_fn,
            }
        )
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "cases": len(cases),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "leak_rate": round(fn / (tp + fn), 4) if tp + fn else 0.0,
        "false_positive_rate": round(fp / (tp + fp), 4) if tp + fp else 0.0,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default=str(CORPUS))
    parser.add_argument("--countries")
    parser.add_argument("--min-f1", type=float, default=0.95)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    result = evaluate(load(Path(args.corpus)), args.countries)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"cases      {result['cases']}")
        print(f"tp/fp/fn   {result['tp']}/{result['fp']}/{result['fn']}")
        print(f"precision  {result['precision']:.2%}")
        print(f"recall     {result['recall']:.2%}")
        print(f"f1         {result['f1']:.2%}")
        print(f"leak rate  {result['leak_rate']:.2%}")
        if args.verbose:
            for row in result["rows"]:
                if row["fp"] or row["fn"]:
                    print(f"  {row['id']:<10} gold={row['gold']} predicted={row['predicted']}")
    if result["f1"] < args.min_f1:
        print(f"FAIL: f1 {result['f1']:.2%} below --min-f1 {args.min_f1:.2%}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
