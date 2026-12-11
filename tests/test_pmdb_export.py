"""pmdb exporter — FocusTracer trace.xml (TraceSchema 2.3) → pmdb XML (PR #7, 0b8b71c).

Fixtures (``tests/fixtures/pmdb_export/<case>/``), taken from the KIO2/pmdb
comparison kit: for three programs, the program (``program.py``), the FocusTracer
trace KIO2 recorded (``kio2_trace.xml``), and pmdb's own recording of the same run,
shown with ``pmdb --show`` (``pmdb_tree.txt``) and exported with
``pmdb --export-xml`` (``pmdb_trace.xml``). ``trace.xsd`` is pmdb's schema at
commit 0b8b71c (``Documentation/trace.xsd``).

pmdb itself (Swift) is not run here: ``pmdb_tree`` below re-implements the tree
``pmdb --show`` prints (``Trace.description`` in pmdb's ``Trace.swift``), and is
itself checked against pmdb's output for pmdb's own recordings.
"""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kio2.pmdb_export import export_pmdb, main

FIXTURES = Path(__file__).parent / "fixtures" / "pmdb_export"
CASES = ["03_flat", "05_input", "06_class"]
NS = "{https://hevs.ch/pmdb}"


# ── a re-implementation of `pmdb --show` (tree of calls with their outcomes) ──


def _describe(value: ET.Element) -> str:
    payload = next(iter(value))
    kind = payload.tag.removeprefix(NS)
    if kind == "none":
        return "none"
    if kind in ("boolean", "integer", "string"):
        return payload.text or ""
    if kind == "float":
        return repr(float(payload.text))
    if kind == "array":
        return "[" + ", ".join(_describe(v) for v in payload) + "]"
    if kind == "table":
        entries = sorted((v.get("label"), _describe(v)) for v in payload)
        return "{" + ", ".join(f"{k}: {v}" for k, v in entries) + "}"
    return f"<{kind}>"  # function, object


def pmdb_tree(xml: bytes | str) -> str:
    root = ET.fromstring(xml.encode() if isinstance(xml, str) else xml)
    out: list[str] = []

    def children(call: ET.Element) -> list[tuple[ET.Element, str | None]]:
        """The shown observations of ``call``: (observation, outcome) pairs."""
        obs = call.find(f"{NS}observations")
        items = list(obs) if obs is not None else []
        shown, i = [], 0
        while i < len(items):
            node, outcome = items[i], None
            if node.tag == f"{NS}call" and i + 1 < len(items):
                nxt, fn = items[i + 1], node.findtext(f"{NS}function")
                if nxt.tag == f"{NS}snap" and nxt.get("label") in (f"{fn}.$result", f"{fn}.$exception"):
                    verb = "->" if nxt.get("label").endswith("$result") else "raised"
                    outcome = f"{verb} {_describe(nxt.find(f'{NS}value'))}"
                    i += 1
            shown.append((node, outcome))
            i += 1
        return shown

    def write(node: ET.Element, outcome: str | None, prefix: tuple[str, bool] | None) -> None:
        line = "" if prefix is None else prefix[0] + ("└─" if prefix[1] else "├─")
        if node.tag == f"{NS}snap":
            out.append(line + "* " + _describe(node.find(f"{NS}value")))
            return
        args = node.find(f"{NS}arguments")
        positional = [_describe(v) for v in args if v.get("label") is None]
        named = sorted((v.get("label"), _describe(v)) for v in args if v.get("label") is not None)
        text = f"call {node.findtext(f'{NS}function')}({', '.join(positional + [f'{k}: {v}' for k, v in named])})"
        out.append(line + "* " + text + (f" {outcome}" if outcome else ""))
        indent = "" if prefix is None else prefix[0] + ("  " if prefix[1] else "│ ")
        shown = children(node)
        for k, (child, child_outcome) in enumerate(shown):
            write(child, child_outcome, (indent, k == len(shown) - 1))

    write(root.find(f"{NS}observations/{NS}call"), None, None)
    return "\n".join(out)


def _read(case: str) -> str:
    """pmdb's own `pmdb --show` output for ``case``."""
    return (FIXTURES / case / "pmdb_tree.txt").read_text(encoding="utf-8").replace("\r", "").strip()


@pytest.mark.parametrize("case", CASES)
def test_tree_renderer_reproduces_pmdb_show(case):
    """The helper prints what `pmdb --show` printed for pmdb's own recording."""
    assert pmdb_tree((FIXTURES / case / "pmdb_trace.xml").read_bytes()) == _read(case)


# ── the exporter ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("case", CASES)
def test_exported_call_tree_matches_pmdb_recording(case):
    xml = export_pmdb(FIXTURES / case / "kio2_trace.xml", source_dir=FIXTURES / case)
    assert pmdb_tree(xml) == _read(case)


def _observations(root: ET.Element) -> list[tuple[str, str, str]]:
    return [(e.tag.removeprefix(NS), e.get("location"), e.findtext(f"{NS}function") or e.get("label"))
            for e in root.iter() if e.tag in (f"{NS}call", f"{NS}snap")]


@pytest.mark.parametrize("case", CASES)
def test_locations_and_labels_match_pmdb_recording(case):
    """Same observations at the same lines as pmdb's own XML, except where the top-level
    call was made from: module code is not in the trace (the call is placed at its `def`)."""
    ours = _observations(ET.fromstring(export_pmdb(FIXTURES / case / "kio2_trace.xml").encode()))
    theirs = _observations(ET.parse(FIXTURES / case / "pmdb_trace.xml").getroot())
    assert len(ours) == len(theirs)
    assert ours[2:] == theirs[2:]                         # [0] is root, [1] the top-level call
    assert ours[1][2] == theirs[1][2]


def test_flat_script_is_named_script():
    xml = export_pmdb(FIXTURES / "03_flat" / "kio2_trace.xml")
    assert "<pmdb:function>__script__</pmdb:function>" in xml
    assert 'label="__script__.$exception"' in xml
    assert "&lt;module&gt;" not in xml


def test_method_names_from_self_type_without_sources(tmp_path):
    """No source at hand (the trace records `program.py`): the `self` heuristic applies."""
    xml = export_pmdb(FIXTURES / "06_class" / "kio2_trace.xml", source_dir=tmp_path)
    assert pmdb_tree(xml) == _read("06_class")


_SOURCE = """class Base:
    def withdraw(self, amount):
        return amount

    @staticmethod
    def make():
        return 1


class Account(Base):
    pass


def outer():
    def inner(x):
        return x
    return inner(1)
"""


def _scope(function, call_line, args=""):
    return (f'<scope function="{function}" file="program.py" call_line="{call_line}">'
            f'<arguments>{args}</arguments><event id="1" type="line"><line>{call_line + 1}</line></event>'
            '<return_value name="return" type="int">1</return_value></scope>')


def test_method_names_from_source_are_qualified_names(tmp_path):
    """With the source, names are pmdb's `co_qualname`: inherited, static, nested functions."""
    self_arg = '<arg name="self" type="Account">&lt;__main__.Account object at 0x1F&gt;</arg>'
    trace = tmp_path / "trace.xml"
    trace.write_text(
        '<?xml version="1.0"?><trace schema_version="2.3"><events><thread id="1">'
        + _scope("withdraw", 2, self_arg + '<arg name="amount" type="int">5</arg>')
        + _scope("make", 5) + _scope("inner", 15, '<arg name="x" type="int">1</arg>')
        + "</thread></events></trace>", encoding="utf-8")
    src = tmp_path / "src"
    src.mkdir()
    (src / "program.py").write_text(_SOURCE, encoding="utf-8")
    names = lambda xml: [e.text for e in ET.fromstring(xml.encode()).iter(f"{NS}function")][1:]  # noqa: E731
    assert names(export_pmdb(trace, source_dir=src)) == ["Base.withdraw", "Base.make", "outer.<locals>.inner"]
    # Without the source: the `self` heuristic names the instance's class; the others stay bare.
    assert names(export_pmdb(trace, source_dir=tmp_path)) == ["Account.withdraw", "make", "inner"]


def test_objects_are_pmdb_objects():
    xml = export_pmdb(FIXTURES / "06_class" / "kio2_trace.xml")
    objects = ET.fromstring(xml.encode()).iter(f"{NS}object")
    payloads = {base64.b64decode(o.text).decode() for o in objects}
    assert payloads and all(p.startswith("<__main__.Account object at 0x") for p in payloads)
    assert "object at 0x" not in pmdb_tree(xml)


def test_values_become_typed_pmdb_values(tmp_path):
    trace = tmp_path / "t.xml"
    trace.write_text(
        '<?xml version="1.0"?><trace schema_version="2.3"><events><thread id="1">'
        '<scope function="f" file="p.py" call_line="1"><arguments>'
        '<arg name="a" type="int">3</arg><arg name="b" type="float">2.5</arg>'
        '<arg name="c" type="bool">True</arg><arg name="d" type="NoneType">None</arg>'
        '<arg name="e" type="str">\'x\'</arg><arg name="f" type="list">[1, \'y\']</arg>'
        '<arg name="g" type="dict">{\'k\': 1}</arg><arg name="h" type="str">\'\\x01\'</arg>'
        '<arg name="i" type="function">&lt;function g at 0x01&gt;</arg>'
        '</arguments><event id="1" type="line"><line>2</line></event>'
        '<return_value name="return" type="int">7</return_value></scope>'
        '</thread></events></trace>', encoding="utf-8")
    xml = export_pmdb(trace, trace_id="00000000-0000-0000-0000-000000000000")
    assert pmdb_tree(xml) == (
        "* call root()\n"
        "└─* call f(3, 2.5, true, none, x, [1, y], {k: 1}, '\\x01', <function g at 0x01>) -> 7")
    assert 'id="00000000-0000-0000-0000-000000000000"' in xml
    assert '<pmdb:snap location="p.py:2" label="f.$result">' in xml


def test_include_vars_adds_labelled_snaps():
    plain = export_pmdb(FIXTURES / "05_input" / "kio2_trace.xml")
    with_vars = export_pmdb(FIXTURES / "05_input" / "kio2_trace.xml", include_vars=True)
    assert with_vars.count("<pmdb:snap") > plain.count("<pmdb:snap")


def _schemas():
    """pmdb's trace.xsd as published, and the same with interleaved observations.

    The published schema lists a call's observations as ``snap*`` followed by
    ``call*``, while an outcome snap must *follow* its call (Traces.md) and
    ``pmdb --export-xml`` writes them interleaved: pmdb's own exports fail it.
    The relaxed schema only turns that sequence into a repeated choice.
    """
    etree = pytest.importorskip("lxml.etree")
    xs = "{http://www.w3.org/2001/XMLSchema}"
    strict = etree.parse(str(FIXTURES / "trace.xsd"))
    relaxed = etree.parse(str(FIXTURES / "trace.xsd"))
    (seq,) = relaxed.xpath("/xs:schema/xs:element[@name='observations']/xs:complexType/xs:sequence",
                           namespaces={"xs": xs[1:-1]})
    seq.tag = f"{xs}choice"
    seq.set("minOccurs", "0")
    seq.set("maxOccurs", "unbounded")
    return etree, etree.XMLSchema(strict), etree.XMLSchema(relaxed)


@pytest.mark.parametrize("case", CASES)
def test_pmdb_own_export_needs_the_relaxed_schema(case):
    etree, strict, relaxed = _schemas()
    doc = etree.parse(str(FIXTURES / case / "pmdb_trace.xml"))
    assert not strict.validate(doc)          # pmdb's own export breaks the snap*/call* order
    assert relaxed.validate(doc), relaxed.error_log


@pytest.mark.parametrize("case", CASES)
def test_output_is_valid_against_pmdb_schema(case):
    etree, _, relaxed = _schemas()
    for vars_ in (False, True):
        doc = etree.fromstring(export_pmdb(FIXTURES / case / "kio2_trace.xml",
                                           include_vars=vars_).encode())
        assert relaxed.validate(doc), relaxed.error_log


def test_command_line(tmp_path, capsysbinary):
    out = tmp_path / "out.xml"
    assert main([str(FIXTURES / "06_class" / "kio2_trace.xml"), "-o", str(out)]) == 0
    assert pmdb_tree(out.read_bytes()) == _read("06_class")
    assert main([str(FIXTURES / "03_flat" / "kio2_trace.xml")]) == 0
    assert "__script__" in capsysbinary.readouterr().out.decode("utf-8")
    assert main([str(tmp_path / "missing.xml")]) == 1


def test_call_location_is_in_the_callers_file(tmp_path):
    """A call into another file is located at the caller's file and line (D3)."""
    trace = tmp_path / "t.xml"
    trace.write_text(
        '<?xml version="1.0"?><trace schema_version="2.3"><events><thread id="1">'
        '<scope function="main" file="main.py" call_line="3"><arguments/>'
        '<event id="1" type="line"><line>4</line></event>'
        '<scope function="helper" file="lib.py" call_line="10"><arguments/>'
        '<event id="2" type="line"><line>11</line></event>'
        '<return_value name="return" type="int">1</return_value></scope>'
        '<return_value name="return" type="int">1</return_value></scope>'
        '</thread></events></trace>', encoding="utf-8")
    calls = {c.findtext(f"{NS}function"): c.get("location")
             for c in ET.fromstring(export_pmdb(trace).encode()).iter(f"{NS}call")}
    assert calls["helper"] == "main.py:4"
    assert calls["main"] == "main.py:3"


def _call_locations(tmp_path, body):
    trace = tmp_path / "t.xml"
    trace.write_text('<?xml version="1.0"?><trace schema_version="2.3"><events><thread id="1">'
                     + body + '</thread></events></trace>', encoding="utf-8")
    return {c.findtext(f"{NS}function"): c.get("location")
            for c in ET.fromstring(export_pmdb(trace).encode()).iter(f"{NS}call")}


def test_call_from_a_lambda_in_another_file_is_located_in_that_file(tmp_path):
    """`sorted(xs, key=lib.KEY)`: the lambda's calls are attached to `main`, at the lambda's file and line."""
    calls = _call_locations(tmp_path,
        '<scope function="main" file="main.py" call_line="3"><arguments/>'
        '<event id="1" type="line"><line>4</line></event>'
        '<scope function="&lt;lambda&gt;" file="lib.py" call_line="2"><arguments/>'
        '<event id="2" type="line"><line>2</line></event>'
        '<scope function="helper" file="lib.py" call_line="5"><arguments/>'
        '<event id="3" type="line"><line>6</line></event>'
        '<return_value name="return" type="int">1</return_value></scope>'
        '<return_value name="return" type="int">1</return_value></scope>'
        '<return_value name="return" type="int">1</return_value></scope>')
    assert calls["helper"] == "lib.py:2"
    assert "<lambda>" not in calls


def test_call_before_any_caller_line_falls_back_to_the_callees_def_line(tmp_path):
    """No line has run in the caller yet: the callee's own file and def line, never a mix."""
    calls = _call_locations(tmp_path,
        '<scope function="main" file="main.py" call_line="3"><arguments/>'
        '<scope function="helper" file="lib.py" call_line="10"><arguments/>'
        '<event id="2" type="line"><line>11</line></event>'
        '<return_value name="return" type="int">1</return_value></scope>'
        '<event id="3" type="line"><line>4</line></event>'
        '<return_value name="return" type="int">1</return_value></scope>')
    assert calls["helper"] == "lib.py:10"
