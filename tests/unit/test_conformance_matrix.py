"""The conformance matrix must cite tests that actually exist.

``docs/FIX44_CONFORMANCE.md`` is only an artifact a bank can trust if every
claim is backed by a test that really runs. This suite parses the matrix,
resolves each cited node id by import, and fails on a stale or invented name.

It also fails if a row is scored *Covered* or *Partial* without citing a test,
which is the rule the document states.
"""

import importlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "FIX44_CONFORMANCE.md"
CITATION = r"`([^`]+::[^`]+)`"
REQUIREMENT_ROW = re.compile(r"^\|\s*[A-Z]+-\d+\s*\|")


def _scored_rows() -> list[str]:
    return [
        line
        for line in DOC.read_text().splitlines()
        if REQUIREMENT_ROW.match(line)
        and ("| Covered |" in line or "| Partial |" in line)
    ]


def _citations() -> list[str]:
    pattern = re.compile(CITATION)
    found: set[str] = set()
    for line in _scored_rows():
        found.update(pattern.findall(line))
    return sorted(found)


def _module_name(node_id: str) -> str:
    path = Path(node_id.split("::")[0])
    if path.parts[0] == "integration":
        return f"tests.integration.{path.stem}"
    if path.parts[0] == "core":
        return f"tests.unit.core.{path.stem}"
    return f"tests.unit.{path.stem}"


def _resolve(node_id: str):
    target = importlib.import_module(_module_name(node_id))
    for part in node_id.split("::")[1:]:
        target = getattr(target, part)
    return target


def test_the_matrix_cites_tests():
    """Guard against the parser silently matching nothing."""
    assert len(_citations()) > 40


def test_the_document_has_no_conflict_markers():
    """A stash or merge conflict must never be committed as prose."""
    markers = ("<<<<<<<", "=======", ">>>>>>>")
    offenders = [
        line for line in DOC.read_text().splitlines()
        if line.startswith(markers)
    ]
    assert not offenders, offenders


def test_every_scored_row_cites_a_test():
    """A Covered or Partial row without a test breaks the document's rule."""
    uncited = [row for row in _scored_rows() if "::" not in row]
    assert not uncited, "rows scored but not backed by a test:\n" + "\n".join(
        uncited
    )


@pytest.mark.parametrize("node_id", _citations())
def test_cited_test_exists(node_id):
    """Every cited node id must resolve to a callable in the suite."""
    assert callable(_resolve(node_id))
