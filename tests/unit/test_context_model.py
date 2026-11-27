"""The optional identifier context model."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from tapisan.analyzer import AnalyzerEngine
from tapisan.analyzer.context_model import (
    MODEL_ENTITIES,
    EntityModel,
    IdentifierContextModel,
    candidate_features,
)

MODEL_PATH = Path(__file__).resolve().parents[2] / "src/tapisan/analyzer/models/identifier-context.json"


def test_model_artifact_ships_and_loads():
    model = IdentifierContextModel.load()
    assert model is not None
    assert set(model.entities) == set(MODEL_ENTITIES)
    payload = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["trained_on"].startswith("MyPII-Bench")


def test_features_are_stable():
    features = candidate_features("IC 900101-14-5567 sah", 3, 17)
    assert "shape:000000-00-0000" in features
    assert "digits:12" in features
    assert any(name.startswith("b:") for name in features)
    assert any(name.startswith("a:") for name in features)


def test_off_by_default():
    assert AnalyzerEngine(["MY"]).context_model is None


def test_can_be_enabled(monkeypatch):
    engine = AnalyzerEngine(["MY"], use_context_model=True)
    assert engine.context_model is not None


def test_the_shipped_model_judges_unlabelled_candidates():
    """The opt-in mode must not be clamped back into a no-op (1.3.0-1.4.5 bug)."""
    model = IdentifierContextModel.load()
    assert model is not None
    assert model.strong_rule_score is None
    assert model.structural_veto_floor is None
    assert model.protect_labelled_fields is True


def test_default_engine_protects_a_valid_nric_without_context():
    """Rules only: a structurally valid NRIC in plain prose stays protected."""
    text = "Sila semak 850715143821 dan maklumkan status."
    assert "MY_NRIC" in {span.entity_type for span in AnalyzerEngine(["MY"]).analyze(text, country="MY")}


def test_opt_in_model_may_veto_an_unlabelled_valid_nric():
    """The documented opt-in trade-off: thin context can veto a valid number."""
    text = "Sila semak 850715143821 dan maklumkan status."
    engine = AnalyzerEngine(["MY"], use_context_model=True)
    assert "MY_NRIC" not in {span.entity_type for span in engine.analyze(text, country="MY")}


def test_opt_in_model_keeps_a_labelled_identifier():
    """An explicit label outranks the model, even a model that rejects everything."""
    model = IdentifierContextModel(entities={"MY_NRIC": EntityModel(bias=-50.0, weights={})})
    engine = AnalyzerEngine(["MY"], score_threshold=0.5, context_model=model)
    text = "No. KP: 900101-14-5567"
    assert "MY_NRIC" in {span.entity_type for span in engine.analyze(text, country="MY")}


def test_opt_in_model_judges_an_unlabelled_candidate():
    """The same always-reject model drops the bare number it is allowed to judge."""
    model = IdentifierContextModel(entities={"MY_NRIC": EntityModel(bias=-50.0, weights={})})
    engine = AnalyzerEngine(["MY"], score_threshold=0.5, context_model=model)
    text = "Sila semak 850715143821 dan maklumkan status."
    assert "MY_NRIC" not in {span.entity_type for span in engine.analyze(text, country="MY")}


def test_the_old_structural_floor_is_still_available():
    """A caller can restore the 1.3 behaviour and keep a valid NRIC on any context."""
    loaded = IdentifierContextModel.load()
    assert loaded is not None
    engine = AnalyzerEngine(["MY"], score_threshold=0.5,
                            context_model=replace(loaded, structural_veto_floor=0.05))
    text = "Sila semak 850715143821 dan maklumkan status."
    assert "MY_NRIC" in {span.entity_type for span in engine.analyze(text, country="MY")}


def test_model_scores_are_deterministic():
    model = IdentifierContextModel.load()
    text = "No. KP: 900101-14-5567"
    first = model.score("MY_NRIC", text, 7, 21)
    second = model.score("MY_NRIC", text, 7, 21)
    assert first == second
    assert 0.0 <= first <= 1.0


def test_person_spans_are_not_scored_by_the_identifier_model():
    model = IdentifierContextModel.load()
    assert model.score("PERSON", "Encik Ahmad", 0, 11) is None
