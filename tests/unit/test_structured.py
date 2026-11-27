"""Structured data: records and CSV."""

from __future__ import annotations

import csv
import io

import pytest

from tapisan import Pipeline, Policy
from tapisan.structured import redact_csv, redact_records


@pytest.fixture()
def pipe():
    return Pipeline(policy=Policy(countries=["MY"]))


def test_records_redact_strings_only(pipe):
    records = [
        {"name": "Ahmad bin Ali", "nric": "900101-14-5567", "age": 34, "active": True},
        {"name": "Siti", "nric": "880322-10-6644", "age": 41, "active": False},
    ]
    out, stats = redact_records(records, pipeline=pipe)
    assert out[0]["age"] == 34 and out[0]["active"] is True
    assert "900101-14-5567" not in out[0]["nric"]
    assert out[0]["nric"].startswith("[[MY_NRIC_")
    assert stats.spans >= 3


def test_fields_limit(pipe):
    records = [{"nric": "900101-14-5567", "note": "call +60 12-345 6789"}]
    out, stats = redact_records(records, pipeline=pipe, fields=["nric"])
    assert out[0]["note"] == "call +60 12-345 6789"
    assert stats.spans == 1


def test_csv_round_trip_preserves_schema(pipe):
    text = "name,nric,amount\nAhmad bin Ali,900101-14-5567,100\n"
    out, stats = redact_csv(io.StringIO(text), pipeline=pipe)
    rows = list(csv.DictReader(io.StringIO(out)))
    assert rows[0]["name"].startswith("[[PERSON_")
    assert "Ahmad" not in out
    assert rows[0]["amount"] == "100"
    assert "900101-14-5567" not in out
    assert stats.spans >= 2


def test_dataframe_if_available(pipe):
    pd = pytest.importorskip("pandas")
    from tapisan.structured import redact_dataframe

    df = pd.DataFrame({"nric": ["900101-14-5567"], "amount": [100]})
    out, stats = redact_dataframe(df, pipeline=pipe)
    assert out.loc[0, "amount"] == 100
    assert "900101-14-5567" not in out.loc[0, "nric"]
    assert stats.spans == 1
