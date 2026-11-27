#!/usr/bin/env python3
"""Rebuild the identifier context model from labelled data.

The shipped model is trained on MyPII-Bench (github.com/sasateguh/mypii,
CC-BY-4.0), using its training splits only. The test splits are never read here.

    python scripts/train_identifier_context.py \
        --mypii-root /path/to/mypii \
        --out src/tapisan/analyzer/models/identifier-context.json

Candidates come from TAPISAN's own recognisers at score 0, so the model only
ever judges spans the detector could already produce. Features come from
`tapisan.analyzer.context_model`, which is also what inference uses.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tapisan.analyzer import AnalyzerEngine  # noqa: E402
from tapisan.analyzer.context_model import MODEL_ENTITIES, candidate_features  # noqa: E402

TARGET = set(MODEL_ENTITIES)


def normalise(entity_type: str) -> str:
    return "MY_PHONE" if entity_type == "PHONE_NUMBER" else entity_type


def load_cases(path: Path) -> list[dict]:
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        text = row.get("teks", row.get("text"))
        spans = []
        for span in row["spans"]:
            entity = span.get("entiti", span.get("entity_type"))
            if entity in TARGET:
                spans.append((normalise(entity), span.get("mula", span.get("start")), span.get("tamat", span.get("end"))))
        cases.append({"text": text, "spans": spans})
    return cases


def train(X: np.ndarray, y: np.ndarray, epochs: int = 1200, l2: float = 1e-3, step: float = 1.0) -> tuple[np.ndarray, float]:
    weights = np.zeros(X.shape[1])
    bias = 0.0
    for epoch in range(epochs):
        probabilities = 1.0 / (1.0 + np.exp(-(X @ weights + bias)))
        error = probabilities - y
        rate = step / (1.0 + epoch / 200)
        weights -= rate * ((X.T @ error) / len(y) + l2 * weights)
        bias -= rate * error.mean()
    return weights, bias


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mypii-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "src/tapisan/analyzer/models/identifier-context.json")
    parser.add_argument("--threshold", type=float, default=0.5)
    args = parser.parse_args()

    train_paths = [
        args.mypii_root / "data/bench/latih.jsonl",
        args.mypii_root / "data/bench_v3/latih3.jsonl",
    ]
    engine = AnalyzerEngine(["MY"], score_threshold=0.5)

    vocab: dict[str, int] = {}
    records: list[tuple[str, set[str], bool]] = []
    for path in train_paths:
        for case in load_cases(path):
            gold = set(case["spans"])
            for span in engine.analyze(case["text"], country="MY", score_threshold=0.0):
                entity = normalise(span.entity_type)
                if entity not in TARGET:
                    continue
                features = candidate_features(case["text"], span.start, span.end)
                for name in features:
                    vocab.setdefault(name, len(vocab))
                records.append((entity, features, (entity, span.start, span.end) in gold))
    print(f"candidates {len(records)}  positives {sum(1 for r in records if r[2])}  features {len(vocab)}")

    entities = {}
    for entity in sorted(TARGET):
        subset = [(features, positive) for group, features, positive in records if group == entity]
        X = np.zeros((len(subset), len(vocab)))
        y = np.zeros(len(subset))
        for row, (features, positive) in enumerate(subset):
            for name in features:
                position = vocab.get(name)
                if position is not None:
                    X[row, position] = 1.0
            y[row] = 1.0 if positive else 0.0
        weights, bias = train(X, y)
        names = sorted(vocab, key=vocab.get)
        entities[entity] = {
            "bias": round(float(bias), 6),
            "weights": {names[int(index)]: round(float(weights[index]), 6)
                        for index in np.nonzero(weights)[0]},
        }
        print(f"  {entity}: {len(subset)} candidates, {int(y.sum())} positives, "
              f"{len(entities[entity]['weights'])} non-zero weights")

    payload = {
        "version": 1,
        "trained_on": "MyPII-Bench latih.jsonl and bench_v3/latih3.jsonl (CC-BY-4.0)",
        "threshold": args.threshold,
        "features": sorted(vocab),
        "entities": entities,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({args.out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
