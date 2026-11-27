"""Person names: source code is never a name, prose names still are."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tapisan.analyzer import AnalyzerEngine

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def my():
    return AnalyzerEngine(["MY"], score_threshold=0.5)


def persons(engine, text):
    return [s.text for s in engine.analyze(text) if s.entity_type == "PERSON"]


def _tracked_source_files() -> list[Path]:
    if shutil.which("git") is not None and (ROOT / ".git").exists():
        listed = subprocess.run(
            ["git", "ls-files", "src", ".github/workflows"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.split()
    else:
        # An exported tree has no git metadata, and it contains exactly the
        # tracked files: walking the same directories yields the list.
        listed = [
            str(path.relative_to(ROOT))
            for base in ("src", ".github/workflows")
            for path in (ROOT / base).rglob("*")
            if path.is_file()
        ]
    # Corpus and test files carry names on purpose.
    return [
        ROOT / path for path in listed
        if "corpus" not in path and "__pycache__" not in path
        and not path.startswith("tests/")
        and not path.endswith((".png", ".jpg", ".pyc"))
    ]


def test_project_source_and_workflows_have_no_person(my):
    files = _tracked_source_files()
    assert files
    hits = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        hits.extend(f"{path.relative_to(ROOT)}: {name!r}" for name in persons(my, text))
    assert hits == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "ask john smith and Wei Ling about the claim, Ping Kumar",
            ["john smith", "Wei Ling", "Ping Kumar"],
        ),
        ("Hi Aisyah, please confirm", ["Aisyah"]),
        ("Kumar a/l Subramaniam submitted the claim", ["Kumar a/l Subramaniam"]),
        ("email from mei ling masuk semalam", ["mei ling"]),
        ("cc tan wei ming", ["tan wei ming"]),
        ("To Farah: please confirm the transfer by 5pm.", ["Farah"]),
        ("Nama: Ahmad\nIC: 900101-14-5567\n", ["Ahmad"]),
        ("Name: Zafrul Aziz, IC 900101-14-5567", ["Zafrul Aziz"]),
        ('{"name": "Ahmad bin Ali", "nric": "900101-14-5567"}', ["Ahmad bin Ali"]),
        ("name,nric\nKumar a/l Subramaniam,880322-10-6644\n", ["Kumar a/l Subramaniam"]),
    ],
)
def test_prose_and_data_names_are_found(my, text, expected):
    assert persons(my, text) == expected


def test_lower_case_needs_a_cue(my):
    # The same words with no cue in front are ordinary text.
    assert persons(my, "john smith and mei ling") == []
    assert persons(my, "ask john smith") == ["john smith"]
    # A Western given name that is also an everyday word is not taken lower-case.
    assert persons(my, "ok mark it done") == []


def test_greeting_survives_a_pasted_code_block(my):
    text = (
        "Hi Aisyah, the build fails here:\n"
        "```python\n"
        "def handler(name: str | None = None) -> None:\n"
        "    return lookup(name)\n"
        "```\n"
        "Can you check?"
    )
    assert persons(my, text) == ["Aisyah"]


@pytest.mark.parametrize(
    "text",
    [
        "name: restore",
        "Install OCR runtime",
        'name = node.get("name")',
        "def __init__(self, *, name: str | None = None) -> None:",
        "self.name = name or self.__class__.__name__",
        "if name is not None and (name or not in_tool):\n    tool, in_tool = name, True",
        "Run `Ahmad Faizal` through the parser.",
        "The Low Priority queue and the Sim Card tab",
        "- name: Lint\n  run: ruff check .",
    ],
)
def test_code_is_not_a_person(my, text):
    assert persons(my, text) == []


def test_yaml_name_keys_are_not_people(my):
    fragment = (
        "services:\n"
        "  api:\n"
        "    container_name: api\n"
        "    labels:\n"
        "      name: Billing Service\n"
        "  worker:\n"
        "    name: Queue Worker\n"
        "jobs:\n"
        "  publish:\n"
        "    name: Publish Package\n"
        "    steps:\n"
        "      - name: Set up Python\n"
        "        uses: actions/setup-python@v5\n"
        "      - name: Build Wheel\n"
        "        run: python -m build\n"
    )
    assert persons(my, fragment) == []
    # Without the surrounding structure, an indented list item is still a config key.
    assert persons(my, "  - name: Billing Service\n    image: example/billing:1\n") == []
