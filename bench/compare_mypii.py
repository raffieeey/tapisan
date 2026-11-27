"""Compare frozen TAPISAN sources with a local checkout of MyPII-Bench.

    python bench/compare_mypii.py --mypii-root /path/to/mypii \
        --baseline-root /path/to/old-tapisan --output /path/to/results

No datasets or models are downloaded. Text and labels remain local. MyPII-Bench
is CC-BY-4.0, by Aiman Malib / Sasa Teguh (github.com/sasateguh/mypii).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

TARGET = {"MY_NRIC", "MY_PHONE", "MY_SSM"}
SPLITS = {
    "ujian": ("data/bench/ujian.jsonl", "38d473fb77bde2371e7d625f9de5d9bd3bf3c9c0280c712896c35682cb9a8657"),
    "ujian2": ("data/bench/ujian2.jsonl", "83ff90b4ef40a7ac5c8a39bf17e54f9b94775010031fca3e17af739aec2de31a"),
    "ujian3": ("data/bench_v3/ujian3.jsonl", "5658ebe3614f5b090c1f6c6836b4a22deffd99937bb2aa7f26601bbe4b92b495"),
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): sha(p) for p in sorted((root / "src/tapisan").rglob("*.py"))}


def load_cases(path: Path, expected_hash: str | None = None) -> list[dict]:
    if expected_hash is not None and sha(path) != expected_hash:
        raise ValueError(f"dataset hash mismatch: {path}")
    cases = []
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["id"] in ids:
            raise ValueError(f"duplicate document: {row['id']}")
        ids.add(row["id"])
        text = row.get("teks", row.get("text"))
        spans = []
        for s in row["spans"]:
            e = s.get("entiti", s.get("entity_type"))
            a, b = s.get("mula", s.get("start")), s.get("tamat", s.get("end"))
            if e not in TARGET or not 0 <= a < b <= len(text):
                raise ValueError(f"invalid label: {row['id']}: {s}")
            spans.append((e, a, b))
        if len(spans) != len(set(spans)):
            raise ValueError(f"duplicate label: {row['id']}")
        cases.append({"id": row["id"], "text": text, "spans": spans})
    return cases


def metric(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0}


def score(cases: list[dict], predictions: list[dict], entities: set[str] = TARGET) -> dict:
    by_id = {r["id"]: r for r in predictions}
    if len(by_id) != len(predictions) or set(by_id) != {d["id"] for d in cases}:
        raise ValueError("prediction document IDs do not exactly match the corpus")
    total = [0, 0, 0]
    buckets = {e: [0, 0, 0] for e in sorted(entities)}
    for d in cases:
        gold = {tuple(s) for s in d["spans"] if s[0] in entities}
        pred = {tuple(s) for s in by_id[d["id"]]["spans"] if s[0] in entities}
        for i, spans in enumerate((gold & pred, pred - gold, gold - pred)):
            total[i] += len(spans)
            for e, _a, _b in spans:
                buckets[e][i] += 1
    return {"documents": len(cases), "gold_spans": total[0] + total[2],
            "overall": metric(*total), "by_entity": {e: metric(*v) for e, v in buckets.items()}}


def predict(root: Path, corpus: Path, out: Path) -> dict:
    # Fresh interpreter for each source tree; an editable install or an earlier
    # imported module must not accidentally make baseline and candidate equal.
    sys.path.insert(0, str(root.resolve() / "src"))
    import tapisan
    from tapisan.analyzer import AnalyzerEngine
    if not Path(tapisan.__file__).resolve().is_relative_to(root.resolve()):
        raise RuntimeError(f"wrong source loaded: {tapisan.__file__}")
    cases = load_cases(corpus)
    engine = AnalyzerEngine(["MY"], score_threshold=0.5)
    start = time.perf_counter()
    with out.open("w", encoding="utf-8") as f:
        for d in cases:
            spans = set()
            for s in engine.analyze(d["text"], country="MY"):
                e = "MY_PHONE" if s.entity_type == "PHONE_NUMBER" else s.entity_type
                if e in TARGET:
                    spans.add((e, s.start, s.end))
            f.write(json.dumps({"id": d["id"], "spans": sorted(spans)}) + "\n")
    return {"seconds": time.perf_counter() - start, "source_hashes": source_hashes(root)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mypii-root", type=Path)
    parser.add_argument("--baseline-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--challenge", type=Path)
    parser.add_argument("--challenge-sha")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--source", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--corpus", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(predict(args.source, args.corpus, args.output)))
        return
    if not args.mypii_root or not args.baseline_root or not args.output:
        parser.error("--mypii-root, --baseline-root and --output are required")
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    datasets = {name: (args.mypii_root / rel, hash_) for name, (rel, hash_) in SPLITS.items()}
    if args.challenge:
        if not args.challenge_sha:
            parser.error("--challenge requires --challenge-sha")
        datasets["challenge"] = (args.challenge, args.challenge_sha)
    result = {
        "method": "Exact entity/start/end span match. Same text, hashes, MY locale, threshold 0.5; generic PHONE_NUMBER -> MY_PHONE.",
        "caveat": "Public synthetic test splits are exposed regression evidence after first use, not fresh holdouts. No score calibrates real-world leakage.",
        "baseline_source": str(args.baseline_root.resolve()), "candidate_source": str(root),
        "splits": {},
    }
    for name, (path, hash_) in datasets.items():
        cases = load_cases(path, hash_)
        if name in SPLITS and len(cases) != 1000:
            raise ValueError(f"expected 1000 documents: {name}")
        row = {"sha256": sha(path), "documents": len(cases)}
        for system, source in (("before", args.baseline_root), ("after", root)):
            preds = out / f"{name}-{system}.jsonl"
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--worker", "--source", str(source),
                 "--corpus", str(path), "--output", str(preds)],
                check=True, capture_output=True, text=True, timeout=180,
            )
            receipt = json.loads(proc.stdout)
            predictions = [json.loads(x) for x in preds.read_text().splitlines()]
            row[system] = {"all_three": score(cases, predictions),
                           "nric_phone": score(cases, predictions, {"MY_NRIC", "MY_PHONE"}),
                           "runtime": receipt, "prediction_sha256": sha(preds)}
            print(name, system, json.dumps(row[system]["all_three"]["overall"]), flush=True)
        result["splits"][name] = row
        (out / "results.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
