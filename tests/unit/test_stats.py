"""Statistics store accounting."""

from __future__ import annotations

import pytest

from tapisan.stats import StatsStore


@pytest.fixture()
def store(tmp_path):
    return StatsStore(tmp_path / "tapisan.db")


def test_empty_summary(store):
    summary = store.summary(24)
    assert summary["totals"]["requests"] == 0
    assert summary["totals"]["protection_pct"] is None  # nothing measured != 100%
    assert summary["by_entity"] == []


def test_protection_math(store):
    store.record(
        host="hermes",
        provider="anthropic",
        spans=2,
        by_entity={"MY_NRIC": 2},
        by_country={"MY": 2},
        chars_in=100,
        chars_out=120,
        chars_masked=40,
        residual_spans=0,
        residual_chars=0,
    )
    totals = store.summary(24)["totals"]
    assert totals["requests"] == 1
    assert totals["sensitive_chars"] == 40
    assert totals["protected_chars"] == 40
    assert totals["protection_pct"] == 100.0
    assert totals["leak_pct"] == 0.0
    assert totals["tokens_masked_est"] == 10.0


def test_leak_is_reported_not_hidden(store):
    store.record(
        host="codex",
        spans=2,
        by_entity={"MY_NRIC": 2},
        chars_masked=20,
        chars_in=100,
        chars_out=90,
        residual_spans=1,
        residual_chars=14,
    )
    totals = store.summary(24)["totals"]
    assert totals["sensitive_chars"] == 34
    assert totals["protected_chars"] == 20
    assert totals["leak_pct"] == pytest.approx(41.18, abs=0.01)


def test_entity_and_host_aggregation(store):
    for host, entity in (("hermes", "MY_NRIC"), ("codex", "EMAIL_ADDRESS"), ("hermes", "MY_NRIC")):
        store.record(host=host, spans=1, by_entity={entity: 1}, chars_masked=10, chars_in=50, chars_out=40)
    summary = store.summary(24)
    assert summary["by_entity"][0] == {"entity_type": "MY_NRIC", "count": 2}
    assert {row["host"]: row["requests"] for row in summary["by_host"]} == {"hermes": 2, "codex": 1}


def test_reset(store):
    store.record(host="hermes", spans=1, chars_masked=5)
    store.reset()
    assert store.summary(24)["totals"]["requests"] == 0
