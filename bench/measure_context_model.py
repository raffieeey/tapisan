#!/usr/bin/env python3
"""Measure the default detector against the opt-in identifier context model.

Both configurations come from the same source tree, so this is the before/after
of `TAPISAN_CONTEXT_MODEL=1` rather than a comparison with another release:

    python bench/measure_context_model.py --mypii-root /path/to/mypii

Splits, documents and hashes are pinned. Nothing is downloaded and the training
splits are never read. MyPII-Bench is CC-BY-4.0, by Aiman Malib / Sasa Teguh
(github.com/sasateguh/mypii).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

TARGET = {"MY_NRIC", "MY_PHONE", "MY_SSM"}
SPLITS = {
    "ujian": ("data/bench/ujian.jsonl", "38d473fb77bde2371e7d625f9de5d9bd3bf3c9c0280c712896c35682cb9a8657"),
    "ujian2": ("data/bench/ujian2.jsonl", "83ff90b4ef40a7ac5c8a39bf17e54f9b94775010031fca3e17af739aec2de31a"),
    "ujian3": ("data/bench_v3/ujian3.jsonl", "5658ebe3614f5b090c1f6c6836b4a22deffd99937bb2aa7f26601bbe4b92b495"),
    "ujian4": ("data/bench_v3/ujian4.jsonl", "6b68aa70513c1071bcb5e457e3385afe312d31be7624830375eb7a6e2d839d8c"),
}


def load_cases(root: Path, rel: str, expected: str) -> list[tuple[str, set[tuple[str, int, int]]]]:
    path = root / rel
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        raise ValueError(f"dataset hash mismatch: {path}")
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        text = row.get("teks", row.get("text"))
        gold = {
            (s.get("entiti", s.get("entity_type")), s.get("mula", s.get("start")), s.get("tamat", s.get("end")))
            for s in row["spans"]
            if s.get("entiti", s.get("entity_type")) in TARGET
        }
        cases.append((text, gold))
    if len(cases) != 1000:
        raise ValueError(f"expected 1000 documents: {path}")
    return cases


def metric(tp: int, fp: int, fn: int) -> dict:
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
        "recall": round(tp / (tp + fn), 4) if tp + fn else 0.0,
        "f1": round(2 * tp / (2 * tp + fp + fn), 4) if 2 * tp + fp + fn else 0.0,
    }


def evaluate(engine, splits: dict[str, list]) -> dict:
    total = [0, 0, 0]
    by_entity = {entity: [0, 0, 0] for entity in sorted(TARGET)}
    per_split = {}
    for name, cases in splits.items():
        counts = [0, 0, 0]
        for text, gold in cases:
            predicted = set()
            for span in engine.analyze(text, country="MY"):
                entity = "MY_PHONE" if span.entity_type == "PHONE_NUMBER" else span.entity_type
                if entity in TARGET:
                    predicted.add((entity, span.start, span.end))
            for index, group in enumerate((gold & predicted, predicted - gold, gold - predicted)):
                counts[index] += len(group)
                total[index] += len(group)
                for entity, _start, _end in group:
                    by_entity[entity][index] += 1
        per_split[name] = metric(*counts)
    return {
        **metric(*total),
        "per_split": per_split,
        "by_entity": {entity: metric(*counts) for entity, counts in by_entity.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mypii-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))
    from tapisan.analyzer import AnalyzerEngine

    splits = {name: load_cases(args.mypii_root, rel, digest) for name, (rel, digest) in SPLITS.items()}
    result = {
        "method": "Exact entity/start/end span match; MY locale, threshold 0.5; generic PHONE_NUMBER -> MY_PHONE.",
        "caveat": "These public test splits have been used during development; they are regression evidence, not a fresh holdout.",
        "documents": sum(len(cases) for cases in splits.values()),
        "gold_spans": sum(len(gold) for cases in splits.values() for _text, gold in cases),
        "rules": evaluate(AnalyzerEngine(["MY"], score_threshold=0.5), splits),
        "context_model": evaluate(AnalyzerEngine(["MY"], score_threshold=0.5, use_context_model=True), splits),
    }
    text = json.dumps(result, indent=2)
    print(text)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
