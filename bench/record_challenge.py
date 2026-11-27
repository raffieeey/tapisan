"""Measure the frozen Malaysia challenge against the current TAPISAN analyzer.

Run from the repository root with ``python bench/record_challenge.py``. This
uses the checked-in corpus only and performs no network access.
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import json
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = ROOT / "tests/corpus/malaysia_challenge/challenge.jsonl"
CHECKSUMS_PATH = CORPUS_PATH.with_name("SHA256SUMS")
OUTPUT_PATH = ROOT / "bench/results/challenge-current.json"
TARGET_ENTITIES = {"MY_NRIC", "MY_PHONE", "MY_SSM"}
# The module the measurement drives. Every file it imports at import time is a
# detection input; the walk below derives that set instead of listing it by hand.
DETECTION_ENTRY_MODULE = "tapisan.analyzer"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def expected_corpus_sha256(checksums_path: Path = CHECKSUMS_PATH) -> str:
    for line in checksums_path.read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        if name.lstrip("*") == CORPUS_PATH.name:
            return digest
    raise ValueError(f"{checksums_path} has no entry for {CORPUS_PATH.name}")


def load_corpus(root: Path = ROOT) -> tuple[list[dict], str]:
    corpus_path = root / "tests/corpus/malaysia_challenge/challenge.jsonl"
    checksums_path = corpus_path.with_name("SHA256SUMS")
    raw = corpus_path.read_bytes()
    corpus_sha256 = sha256_bytes(raw)
    expected = expected_corpus_sha256(checksums_path)
    if corpus_sha256 != expected:
        raise ValueError(
            f"challenge corpus SHA-256 mismatch: expected {expected}, actual {corpus_sha256}"
        )

    rows = []
    seen_ids = set()
    seen_texts = set()
    for line_number, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"challenge.jsonl line {line_number} is not valid JSON: {exc}") from exc
        if not isinstance(row, dict) or set(row) != {"id", "text", "spans"}:
            raise ValueError(f"challenge.jsonl line {line_number}: expected id, text, spans")
        if not isinstance(row["id"], str) or not row["id"]:
            raise ValueError(f"challenge.jsonl line {line_number}: invalid id")
        if not isinstance(row["text"], str) or not isinstance(row["spans"], list):
            raise TypeError(f"challenge.jsonl line {line_number}: invalid text or spans")
        if row["id"] in seen_ids or row["text"] in seen_texts:
            raise ValueError(f"challenge.jsonl line {line_number}: duplicate id or document text")
        seen_ids.add(row["id"])
        seen_texts.add(row["text"])

        previous_end = 0
        seen_spans = set()
        for span in row["spans"]:
            if not isinstance(span, dict) or set(span) != {"entity_type", "start", "end"}:
                raise ValueError(f"challenge.jsonl line {line_number}: malformed span {span!r}")
            entity, start, end = span["entity_type"], span["start"], span["end"]
            if entity not in TARGET_ENTITIES:
                raise ValueError(f"challenge.jsonl line {line_number}: unsupported entity {entity!r}")
            if type(start) is not int or type(end) is not int:
                raise ValueError(f"challenge.jsonl line {line_number}: offsets must be integers")
            if not previous_end <= start < end <= len(row["text"]):
                raise ValueError(f"challenge.jsonl line {line_number}: invalid offsets {start}:{end}")
            if row["text"][start:end] != row["text"][start:end].strip():
                raise ValueError(f"challenge.jsonl line {line_number}: gold span has surrounding whitespace")
            key = (entity, start, end)
            if key in seen_spans:
                raise ValueError(f"challenge.jsonl line {line_number}: duplicate gold span {key!r}")
            seen_spans.add(key)
            previous_end = end
        rows.append(row)

    if len(rows) != 227:
        raise ValueError(f"expected 227 challenge documents, got {len(rows)}")
    return rows, corpus_sha256


def metric(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def _module_file(src: Path, module: str) -> Path | None:
    base = src.joinpath(*module.split("."))
    if base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    return None


def _import_time_imports(tree: ast.Module):
    """Yield imports that run when a module is imported, not inside function bodies."""
    pending = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if isinstance(node, ast.Import | ast.ImportFrom):
            yield node
        else:
            pending.extend(ast.iter_child_nodes(node))


def detection_sources(root: Path = ROOT) -> list[str]:
    """Return the source files that determine what the analyzer detects.

    Walks import statements starting at ``tapisan.analyzer`` and returns every
    in-package file it reaches, as repo-relative POSIX paths. ``pipeline.py``,
    ``cli.py``, ``restore.py`` and the proxy consume the analyzer; the analyzer
    does not import them, so they are not part of the set.

    Two deliberate limits:
    - ``src/tapisan/__init__.py`` is skipped. Python runs it on any
      ``tapisan.*`` import, but it only re-exports names and sets ``__version__``.
      Nested package ``__init__`` files are included.
    - Imports inside function bodies are not followed (``types.py`` imports the
      vault lazily in ``Redaction.restore``). The integration test checks that no
      *function* outside this set is called during a measurement; import-time code
      reached through the package root is not traced.
    """
    src = root / "src"
    root_init = src / "tapisan" / "__init__.py"
    seen: set[str] = set()
    pending = [DETECTION_ENTRY_MODULE]
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        path = _module_file(src, module)
        if path is None or path == root_init:
            continue
        seen.add(module)
        # Importing a.b.c also runs the __init__ of a.b (and a); the root is skipped above.
        parts = module.split(".")
        pending.extend(".".join(parts[:end]) for end in range(1, len(parts)))
        is_package = path.name == "__init__.py"
        for node in _import_time_imports(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                pending.extend(alias.name for alias in node.names)
                continue
            if node.level:
                anchor = module.split(".") if is_package else module.split(".")[:-1]
                anchor = anchor[: len(anchor) - (node.level - 1)]
                base = ".".join(anchor + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            pending.append(base)
            pending.extend(f"{base}.{alias.name}" for alias in node.names)
    return sorted(_module_file(src, module).relative_to(root).as_posix() for module in seen)


def detection_source_hashes(root: Path = ROOT) -> dict[str, str]:
    """Hash exactly the files in :func:`detection_sources`."""
    return {path: sha256_bytes((root / path).read_bytes()) for path in detection_sources(root)}


def measure_challenge(root: Path = ROOT) -> dict:
    rows, corpus_sha256 = load_corpus(root)
    source_root = (root.resolve() / "src").as_posix()
    if source_root in sys.path:
        sys.path.remove(source_root)
    sys.path.insert(0, source_root)
    tapisan = importlib.import_module("tapisan")
    module_path = tapisan.__file__
    if module_path is None or not Path(module_path).resolve().is_relative_to(root.resolve()):
        raise RuntimeError(f"wrong TAPISAN source loaded: {module_path}")
    engine_type = importlib.import_module("tapisan.analyzer").AnalyzerEngine
    engine = engine_type(["MY"], score_threshold=0.5)
    totals = [0, 0, 0]
    group_totals = defaultdict(lambda: [0, 0, 0])
    group_documents = Counter()
    group_gold_spans = Counter()
    invalid_nric_emissions = []
    matched_spans = []

    for row in rows:
        group = row["id"].rsplit("-", 1)[0]
        group_documents[group] += 1
        gold = {
            (span["entity_type"], span["start"], span["end"])
            for span in row["spans"]
        }
        group_gold_spans[group] += len(gold)
        predicted = set()
        prediction_text = {}
        for span in engine.analyze(row["text"], country="MY"):
            entity = "MY_PHONE" if span.entity_type == "PHONE_NUMBER" else span.entity_type
            if entity not in TARGET_ENTITIES:
                continue
            if not 0 <= span.start < span.end <= len(row["text"]):
                raise ValueError(f"{row['id']}: analyzer emitted invalid offsets {span.start}:{span.end}")
            if span.text != row["text"][span.start:span.end]:
                raise ValueError(f"{row['id']}: emitted span text does not match its source offsets")
            key = (entity, span.start, span.end)
            predicted.add(key)
            prediction_text[key] = span.text
            if group == "nric-invalid" and entity == "MY_NRIC":
                invalid_nric_emissions.append((row["id"], span.start, span.end, span.text))

        tp = gold & predicted
        fp = predicted - gold
        fn = gold - predicted
        for bucket, values in ((totals, (tp, fp, fn)), (group_totals[group], (tp, fp, fn))):
            bucket[0] += len(values[0])
            bucket[1] += len(values[1])
            bucket[2] += len(values[2])
        for entity, start, end in sorted(tp):
            matched_spans.append(
                {
                    "id": row["id"],
                    "entity_type": entity,
                    "start": start,
                    "end": end,
                    "emitted_text": prediction_text[(entity, start, end)],
                    "gold_text": row["text"][start:end],
                }
            )

    by_group = {}
    for group in sorted(group_totals):
        by_group[group] = {
            "documents": group_documents[group],
            "gold_spans": group_gold_spans[group],
            **metric(*group_totals[group]),
        }

    return {
        "corpus_sha256": corpus_sha256,
        "documents": len(rows),
        "gold_spans": sum(len(row["spans"]) for row in rows),
        "overall": metric(*totals),
        "by_group": by_group,
        "invalid_nric_emissions": invalid_nric_emissions,
        "matched_spans": matched_spans,
    }


def build_record() -> dict:
    measured = measure_challenge()
    return {
        "schema_version": 2,
        "command": "python bench/record_challenge.py",
        "recorded_at_utc": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "method": (
            "Exact entity/start/end span match; group is the document id before its final hyphen; "
            "MY locale, threshold 0.5; generic PHONE_NUMBER -> MY_PHONE."
        ),
        "corpus": {
            "path": "tests/corpus/malaysia_challenge/challenge.jsonl",
            "sha256": measured["corpus_sha256"],
            "documents": measured["documents"],
            "gold_spans": measured["gold_spans"],
        },
        "detection_source_method": (
            f"import-time import graph of {DETECTION_ENTRY_MODULE}, excluding src/tapisan/__init__.py "
            "(see detection_sources in bench/record_challenge.py)"
        ),
        "detection_source_sha256": detection_source_hashes(),
        "overall": measured["overall"],
        "by_group": measured["by_group"],
    }


def main() -> None:
    record = build_record()
    OUTPUT_PATH.write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    overall = record["overall"]
    print(
        f"Wrote {OUTPUT_PATH.relative_to(ROOT)}: "
        f"TP/FP/FN={overall['tp']}/{overall['fp']}/{overall['fn']} "
        f"F1={overall['f1']:.6f}"
    )


if __name__ == "__main__":
    main()
