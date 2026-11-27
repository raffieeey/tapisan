"""TAPISAN - the privacy layer between your agent and the model.

TAPISAN detects, masks and re-identifies personal data on the way in and out of an
LLM request.  It is deliberately dependency-free: the core runs on the standard
library so it can be embedded in agent CLIs without pulling a 600 MB NLP model
into every process.

Quick start::

    from tapisan import Pipeline
    pipe = Pipeline(countries=["MY"])
    result = pipe.redact("NRIC 900101-14-5567, call +60 12-345 6789")
    result.text        # 'NRIC [[MY_NRIC_...]], call [[PHONE_NUMBER_...]]'
    result.restore()   # original text, restored from the local vault
"""

from __future__ import annotations

from .analyzer import AnalyzerEngine
from .anonymizer import AnonymizerEngine
from .pipeline import Pipeline
from .policy import Policy
from .types import Redaction, RedactionItem, Span

__all__ = [
    "AnalyzerEngine",
    "AnonymizerEngine",
    "Pipeline",
    "Policy",
    "Redaction",
    "RedactionItem",
    "Span",
    "__version__",
]

__version__ = "1.4.6"
