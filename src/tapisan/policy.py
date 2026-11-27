"""Policy: which countries, which threshold, which operator for which entity.

The default is deliberately conservative for credentials (always tokenised) and
slightly less aggressive for low-sensitivity location data.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any

from .analyzer.countries import normalise_countries

# Tools that may receive real values in their arguments.  Everything else gets
# the surrogate.  The list is deliberately short: local file access and prompts
# shown to the user.  Shell, HTTP, browser, messaging and MCP tools are absent
# because their arguments can leave the machine.
DEFAULT_RESTORE_TOOLS = frozenset(
    {
        # Claude Code
        "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS",
        "TodoWrite", "AskUserQuestion", "ExitPlanMode",
        # Codex
        "apply_patch", "update_plan", "view_image",
        # Hermes
        "read_file", "write_file", "patch", "search_files", "todo", "clarify",
    }
)


def parse_restore_tools(spec: str | Iterable[str] | None) -> frozenset[str]:
    """Turn ``"default,Bash,mcp__files__*"`` into a set of names and globs.

    ``default`` expands to :data:`DEFAULT_RESTORE_TOOLS`, ``*`` (or ``all``)
    restores into every tool call that names its tool, ``none`` restores into
    no tool call.
    """
    if spec is None:
        return DEFAULT_RESTORE_TOOLS
    parts = spec.split(",") if isinstance(spec, str) else list(spec)
    names: set[str] = set()
    for part in parts:
        item = str(part).strip()
        if not item or item.lower() == "none":
            continue
        if item.lower() == "default":
            names |= DEFAULT_RESTORE_TOOLS
        elif item.lower() == "all":
            names.add("*")
        else:
            names.add(item)
    return frozenset(names)


@dataclass(frozen=True)
class OperatorConfig:
    """How one entity type (or sensitivity band) should be rewritten."""

    type: str = "tokenize"
    params: Mapping[str, Any] = field(default_factory=dict)


def _op(kind: str, **params: Any) -> OperatorConfig:
    return OperatorConfig(kind, params)


@dataclass
class Policy:
    countries: Sequence[str] = ("MY",)
    score_threshold: float = 0.5
    # Entity-specific operators win over sensitivity defaults.
    operators: dict[str, OperatorConfig] = field(default_factory=dict)
    # Fallback by sensitivity band.
    sensitivity_operators: dict[str, OperatorConfig] = field(
        default_factory=lambda: {
            "critical": _op("tokenize"),
            "high": _op("tokenize"),
            "medium": _op("tokenize"),
            "low": _op("tokenize"),
        }
    )
    allow_entities: set[str] | None = None
    deny_entities: set[str] = field(default_factory=set)
    # PDPA "sensitive personal data" detectors (religion, politics, health,
    # offences).  Turn off if you only want identifiers.
    pdpa_sensitive: bool = True
    # Re-scan the redacted payload and record anything still detected.  It is
    # cheap, and a leak rate is meaningless without it.
    verify_output: bool = True
    # Longest window scanned in one regex pass.  Longer inputs are chunked with
    # overlap, never truncated.
    max_scan_chars: int = 200_000
    # Tool names (or globs) whose arguments may be restored to real values.
    # ``None`` reads ``TAPISAN_RESTORE_TOOLS`` and falls back to the default list.
    restore_tools: Any = None

    def __post_init__(self) -> None:
        self.countries = normalise_countries(self.countries)
        if self.restore_tools is None:
            self.restore_tools = os.environ.get("TAPISAN_RESTORE_TOOLS")
        self.restore_tools = parse_restore_tools(self.restore_tools)
        if not self.pdpa_sensitive:
            self.deny_entities = set(self.deny_entities) | {
                "MY_RELIGION",
                "MY_POLITICAL_OPINION",
                "MY_HEALTH_INFO",
                "MY_CRIMINAL_OFFENCE",
            }

    def operator_for(self, entity_type: str, sensitivity: str) -> OperatorConfig:
        if entity_type in self.operators:
            return self.operators[entity_type]
        if entity_type.endswith("_PHONE") and "PHONE_NUMBER" in self.operators:
            return self.operators["PHONE_NUMBER"]
        return self.sensitivity_operators.get(sensitivity, OperatorConfig("tokenize"))

    def allows(self, entity_type: str) -> bool:
        # Generic telephone policies remain applicable when a recognizer starts
        # emitting a more specific country label. Exact operators win above.
        aliases = {entity_type}
        if entity_type.endswith("_PHONE"):
            aliases.add("PHONE_NUMBER")
        if aliases & self.deny_entities:
            return False
        if self.allow_entities is not None:
            return bool(aliases & self.allow_entities)
        return True

    def allows_tool_restore(self, tool_name: str | None) -> bool:
        """May this tool's arguments carry real values?  Unknown names may not.

        Not even under ``*``: it means every named tool, and a call that does
        not say which tool it is cannot be shown to be one of them.
        """
        if not tool_name:
            return False
        patterns = self.restore_tools
        if "*" in patterns:
            return True
        return tool_name in patterns or any(fnmatchcase(tool_name, p) for p in patterns)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Policy:
        operators = {
            key: OperatorConfig(value.get("type", "tokenize"), value.get("params", {}))
            for key, value in (data.get("operators") or {}).items()
        }
        sensitivity = {
            key: OperatorConfig(value.get("type", "tokenize"), value.get("params", {}))
            for key, value in (data.get("sensitivity_operators") or {}).items()
        }
        policy = cls(
            countries=data.get("countries", ("MY",)),
            score_threshold=float(data.get("score_threshold", 0.5)),
            operators=operators,
            allow_entities=set(data["allow_entities"]) if data.get("allow_entities") else None,
            deny_entities=set(data.get("deny_entities") or ()),
            pdpa_sensitive=bool(data.get("pdpa_sensitive", True)),
            verify_output=bool(data.get("verify_output", True)),
            restore_tools=data.get("restore_tools"),
        )
        if sensitivity:
            policy.sensitivity_operators = sensitivity
        return policy

    def to_dict(self) -> dict[str, Any]:
        return {
            "countries": list(self.countries),
            "score_threshold": self.score_threshold,
            "operators": {k: {"type": v.type, "params": dict(v.params)} for k, v in self.operators.items()},
            "sensitivity_operators": {
                k: {"type": v.type, "params": dict(v.params)} for k, v in self.sensitivity_operators.items()
            },
            "allow_entities": sorted(self.allow_entities) if self.allow_entities else None,
            "deny_entities": sorted(self.deny_entities),
            "pdpa_sensitive": self.pdpa_sensitive,
            "verify_output": self.verify_output,
            "restore_tools": sorted(self.restore_tools),
        }
