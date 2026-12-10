"""End to end: record the KIO2/pmdb comparison kit, export to pmdb, compare call trees.

Fixtures (``tests/fixtures/pmdb_kit/<case>/``): the nine programs of the
KIO2/pmdb comparison kit (``program.py``; ``05_input`` also reads ``stdin.txt``)
and pmdb's own recording of each, as printed by ``pmdb --show``
(``pmdb_tree.txt``). For ``07_recursion`` only the first lines of pmdb's tree
are kept (``pmdb_tree_head.txt``): pmdb records ~988 recursive frames (1 MB of
text), FocusTracer stops recording at its call-depth limit (``max_depth``,
default 100).

Each program is recorded the way KIO2 records it (``kio2.runner.run_trace``:
``python -m focustracer run`` in a subprocess, targets discovered), exported
with ``kio2.pmdb_export`` and rendered with the ``pmdb --show`` re-implementation
of ``test_pmdb_export``. This guards FocusTracer's recorder (depth limit,
exceptions caught in the raising frame, frames closed by a RecursionError) and
the exporter together.
"""

from __future__ import annotations

import functools
import re
import shutil
from pathlib import Path

import pytest

from kio2 import runner
from kio2.pmdb_export import export_pmdb
from test_pmdb_export import pmdb_tree

KIT = Path(__file__).parent / "fixtures" / "pmdb_kit"
IDENTICAL = ["01_crash", "02_silent", "03_flat", "04_no_call", "05_input", "06_class",
             "08_swallowed", "09_logic"]


def _record_and_export(case: str, tmp_path: Path, monkeypatch) -> tuple[str, dict]:
    src = KIT / case
    shutil.copy(src / "program.py", tmp_path / "program.py")
    stdin = src / "stdin.txt"
    # run_trace has no stdin parameter: feed the subprocess (always, so that a
    # program never reads the test runner's own stdin).
    run = functools.partial(runner.subprocess.run,
                            input=stdin.read_text(encoding="utf-8") if stdin.exists() else "")
    monkeypatch.setattr(runner.subprocess, "run", run)
    outcome: dict = {}
    trace = runner.run_trace(str(tmp_path / "program.py"), output_path=str(tmp_path / "trace.xml"),
                             outcome=outcome)
    monkeypatch.undo()

    from focustracer.validate.validator import validate_xml_against_xsd

    ok, errors = validate_xml_against_xsd(trace)
    assert ok, errors
    return pmdb_tree(export_pmdb(trace, source_dir=tmp_path)), outcome


def _expected(case: str, name: str = "pmdb_tree.txt") -> str:
    return (KIT / case / name).read_text(encoding="utf-8").replace("\r", "").strip()


@pytest.mark.parametrize("case", IDENTICAL)
def test_kit_program_call_tree_matches_pmdb(case, tmp_path, monkeypatch):
    tree, outcome = _record_and_export(case, tmp_path, monkeypatch)
    assert tree == _expected(case)
    assert (outcome["returncode"] == 0) == (" raised " not in tree.splitlines()[1])


def test_kit_recursion_matches_pmdb_up_to_the_depth_limit(tmp_path, monkeypatch):
    """07: identical to pmdb's tree for the frames FocusTracer records.

    Two known differences remain. FocusTracer records 100 frames below ``main``
    (``max_depth``), pmdb ~988. And under FocusTracer the recursion limit is hit
    while CPython calls the trace function, so the program's RecursionError reads
    "maximum recursion depth exceeded while calling a Python object" (the stderr
    of the traced run says the same); without a tracer it has no suffix.
    """
    tree, outcome = _record_and_export("07_recursion", tmp_path, monkeypatch)
    assert outcome["returncode"] == 1 and outcome["error_line"].startswith("RecursionError")
    lines = re.sub(r"maximum recursion depth exceeded[^,}]*", "maximum recursion depth exceeded",
                   tree).splitlines()
    head = _expected("07_recursion", "pmdb_tree_head.txt").splitlines()
    assert lines == head
    # Every recorded frame is closed: the frames the RecursionError unwound
    # (fix: they used to stay open, with no outcome) ...
    calls = [line for line in lines if "call countdown_sum(" in line]
    assert len(calls) == 4 + 100
    assert all(line.endswith("type: RecursionError}") for line in calls[4:])
    # ... the deepest recorded one is countdown_sum(-193): 5, 3, ..., -193.
    assert "call countdown_sum(-193) raised" in lines[-1]
