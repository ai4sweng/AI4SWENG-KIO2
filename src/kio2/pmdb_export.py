"""KIO2 → pmdb exporter: convert a FocusTracer ``trace.xml`` into a pmdb XML trace.

Input: a FocusTracer trace, TraceSchema 2.3 (``schema/trace_schema_v2.3.xsd``).
Output: a pmdb trace in pmdb's human-readable XML format as defined by pmdb
**PR #7, branch ``ci``, commit 0b8b71c** (``Documentation/trace.xsd`` and
``Documentation/Traces.md`` there). pmdb (HES-SO) reads it with
``pmdb --show <file>`` or opens it as any other trace.

    python -m kio2.pmdb_export trace.xml -o trace.pmdb.xml [--vars] [--source-dir DIR]

Read-only over the trace; nothing is executed. Standard library only.

Mapping (pmdb records calls and their outcomes, so only the call tree is kept):

* ``scope``         → ``pmdb:call``; location = caller ``file:line`` (the last line
  the caller executed before the call); arguments in order, all positional.
* ``return_value``  → ``pmdb:snap`` labelled ``<function>.$result`` after the call,
  located at the last line the function executed (as pmdb's recorder does).
* ``exception``     → ``pmdb:snap`` labelled ``<function>.$exception`` holding a
  table ``{message, type}`` (only when the scope has no return value).
* generator / comprehension / lambda frames (``<genexpr>`` …) are not calls in
  pmdb: their calls are attached to the enclosing call, as pmdb's recorder does.
* ``--vars``: each variable change also becomes a ``pmdb:snap`` labelled with
  the variable name, at the line that made the change.
* All threads go under pmdb's single ``root`` call.

Values are ``repr`` strings in FocusTracer. Python literals are turned into typed
pmdb values (``ast.literal_eval``: none, boolean, integer, float, string, array
for list/tuple/set, table for dict). A default object repr
(``<module.Class object at 0x…>``) becomes a ``pmdb:object`` — pmdb shows it as
``<object>``; its payload is the base64 of the repr text, not the pickle pmdb's
own Python recorder stores, so it cannot be unpickled. Anything else stays a
string (custom ``__repr__``, functions, truncated values …).

Names, to match what pmdb's Python recorder writes (``code.co_qualname``):

* A top-level ``<module>`` scope (a flat script traced as a whole) is named
  ``__script__``, the name under which a script is recorded by pmdb when wrapped
  in a function (the convention of the KIO2/pmdb comparison kit; pmdb itself
  does not record module code).
* Methods get their qualified name (``Account.__init__``). If the scope's source
  file can be read (its base name under ``source_dir``, or its path as
  recorded), the qualified name is taken from the source (``ast``) by the
  function's first line — exact, nested functions included
  (``outer.<locals>.inner``). Otherwise a heuristic is used: when the first
  parameter is named ``self`` and the trace records its type, the name becomes
  ``<type>.<function>``. Limits of the heuristic: a method inherited from a base
  class is named after the instance's class (pmdb: the defining class);
  ``classmethod``/``staticmethod``, nested classes and nested functions keep the
  bare name.

Known differences that the trace cannot fix: keyword-only arguments are not
labelled (FocusTracer does not record parameter kinds); where the top-level
call was made from is not in the trace (it is placed at the function's ``def``
line, ``file:0`` for ``__script__``); the outcome of a function that ends with
an exhausted ``for`` loop is placed in the loop body rather than on its header;
FocusTracer's call-depth limit and exceptions caught inside the raising
function are reflected as recorded.
"""

from __future__ import annotations

import argparse
import ast
import base64
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

PMDB_NAMESPACE = "https://hevs.ch/pmdb"
PMDB_FORMAT = "pmdb XML trace, PR #7 (branch ci, commit 0b8b71c), Documentation/trace.xsd"
SCRIPT_FUNCTION = "__script__"

_OBJECT_REPR = re.compile(r"<(?:[\w.]+\.)?\w+ object at 0x[0-9A-Fa-f]+>")
_IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
# Characters XML 1.0 cannot hold, even escaped (escapes read by the re module).
_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def export_pmdb(
    trace_xml_path: str | Path,
    out_path: str | Path | None = None,
    *,
    include_vars: bool = False,
    source_dir: str | Path | None = None,
    trace_id: str | None = None,
) -> str:
    """Convert the FocusTracer trace at ``trace_xml_path`` to pmdb XML.

    Returns the XML document; also writes it (UTF-8) to ``out_path`` if given.
    ``source_dir`` is where to look for the traced sources (by base name) for
    exact method names. ``trace_id`` fixes the trace's UUID (random by default).
    """
    root = ET.parse(trace_xml_path).getroot()
    exporter = _Exporter(include_vars, Path(source_dir) if source_dir else None)
    trace = ET.Element("pmdb:trace", {"xmlns:pmdb": PMDB_NAMESPACE,
                                      "id": (trace_id or str(uuid.uuid4())).upper()})
    observations = ET.SubElement(trace, "pmdb:observations")
    root_call = ET.SubElement(observations, "pmdb:call", location="<root>:0")
    ET.SubElement(root_call, "pmdb:function").text = "root"
    ET.SubElement(root_call, "pmdb:arguments")
    top = ET.SubElement(root_call, "pmdb:observations")
    for thread in root.iter("thread"):
        for scope in thread.findall("scope"):
            exporter.call(top, scope, f'{scope.get("file")}:{scope.get("call_line", 0)}',
                          top_level=True)
    ET.indent(trace)
    text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(trace, encoding="unicode") + "\n"
    if out_path is not None:
        Path(out_path).write_text(text, encoding="utf-8")
    return text


class _Exporter:
    def __init__(self, include_vars: bool, source_dir: Path | None) -> None:
        self.include_vars = include_vars
        self.source_dir = source_dir
        self._qualnames: dict[str, dict[tuple[int, str], str]] = {}

    # ── calls ────────────────────────────────────────────────────────────────

    def call(self, parent: ET.Element, scope: ET.Element, location: str, top_level: bool = False) -> None:
        name = self.function_name(scope, top_level)
        file = scope.get("file", "")
        call = ET.SubElement(parent, "pmdb:call", location=location)
        ET.SubElement(call, "pmdb:function").text = _xml_text(name)
        arguments = ET.SubElement(call, "pmdb:arguments")
        for arg in scope.findall("arguments/arg"):
            arguments.append(_value(arg.text or "", arg.get("type")))
        observations = ET.SubElement(call, "pmdb:observations")
        self.walk(observations, scope, file, {})
        if not len(observations):
            call.remove(observations)  # pmdb omits an empty list of observations

        ret, exc = scope.find("return_value"), scope.find("exception")
        at = f'{file}:{_last_line(scope) or scope.get("call_line", "0")}'
        if exc is not None and ret is None:
            snap = ET.SubElement(parent, "pmdb:snap", location=at, label=f"{name}.$exception")
            value = ET.SubElement(snap, "pmdb:value")
            table = ET.SubElement(value, "pmdb:table")
            for label, text in (("message", exc.findtext("value")), ("type", exc.findtext("type"))):
                entry = ET.SubElement(table, "pmdb:value", label=label)
                ET.SubElement(entry, "pmdb:string").text = _xml_text(text or "")
        elif ret is not None:
            snap = ET.SubElement(parent, "pmdb:snap", location=at, label=f"{name}.$result")
            snap.append(_value(ret.text or "", ret.get("type")))

    def walk(self, parent: ET.Element, node: ET.Element, file: str, state: dict) -> None:
        """Emit the observations of the children of a scope / loop / iteration."""
        for child in node:
            if child.tag == "event" and child.get("type") == "line":
                line = child.findtext("line")
                state["line"] = line
                if self.include_vars and "prev" in state:
                    # FocusTracer attaches a change to the line event *after* the
                    # assignment ran; the assignment is the previous line event.
                    for change in child.iter("change"):
                        new = change.find("new")
                        if new is not None:
                            snap = ET.SubElement(parent, "pmdb:snap",
                                                 location=f'{file}:{state["prev"]}',
                                                 label=change.get("name", ""))
                            snap.append(_value(new.text or "", change.get("type")))
                state["prev"] = line
            elif child.tag in ("loop", "iteration"):
                self.walk(parent, child, file, state)
            elif child.tag == "scope" and child.get("function", "").startswith("<") \
                    and child.get("function") != "<module>":
                # generator / comprehension / lambda frames: keep only their calls, like pmdb
                inner_file, inner_state = file, {"line": state.get("line")}
                if child.get("function") == "<lambda>" and child.get("file") not in (None, "", file):
                    # a lambda defined in another file: its lines are in that file, and
                    # the caller's line is not, so it starts with no line (fallback)
                    inner_file, inner_state = child.get("file"), {}
                self.walk(parent, child, inner_file, inner_state)
            elif child.tag == "scope":
                # The call is located in the caller: its file and the last line it ran.
                # With no line yet, fall back to the callee's own def line and file.
                if state.get("line") is not None:
                    location = f'{file}:{state["line"]}'
                else:
                    location = f'{child.get("file")}:{child.get("call_line")}'
                self.call(parent, child, location)

    # ── names ────────────────────────────────────────────────────────────────

    def function_name(self, scope: ET.Element, top_level: bool) -> str:
        name = scope.get("function", "")
        if name == "<module>":
            return SCRIPT_FUNCTION if top_level else name
        qualname = self._from_source(scope.get("file", ""), scope.get("call_line"), name)
        if qualname:
            return qualname
        args = scope.findall("arguments/arg")
        if args and args[0].get("name") == "self":
            owner = args[0].get("type") or ""
            if _IDENTIFIER.fullmatch(owner):
                return f"{owner}.{name}"
        return name

    def _from_source(self, file: str, first_line: str | None, name: str) -> str | None:
        if not file or not first_line or not first_line.isdigit():
            return None
        if file not in self._qualnames:
            self._qualnames[file] = self._parse(file)
        return self._qualnames[file].get((int(first_line), name))

    def _parse(self, file: str) -> dict[tuple[int, str], str]:
        candidates = [Path(file)]
        if self.source_dir is not None:  # an explicit source folder wins over the recorded path
            candidates.insert(0, self.source_dir / Path(file).name)
        for path in candidates:
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
                continue
            return _qualnames(tree)
        return {}


def _last_line(node: ET.Element) -> str | None:
    """The last line the frame of ``node`` executed: where it returned or raised.

    Only the frame's own line events count (loops included, nested scopes not);
    pmdb records an outcome at the frame's current line (``frame.f_lineno``).
    """
    last = None
    for child in node:
        if child.tag == "event" and child.get("type") == "line":
            last = child.findtext("line") or last
        elif child.tag in ("loop", "iteration"):
            last = _last_line(child) or last
    return last


def _qualnames(tree: ast.AST) -> dict[tuple[int, str], str]:
    """Map (first line, name) of every function in ``tree`` to its ``co_qualname``."""
    found: dict[tuple[int, str], str] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = prefix + child.name
                # co_firstlineno is the first decorator's line when there are decorators.
                lines = {child.lineno, *(d.lineno for d in child.decorator_list)}
                for line in lines:
                    found[(line, child.name)] = qualname
                visit(child, qualname + ".<locals>.")
            elif isinstance(child, ast.ClassDef):
                visit(child, prefix + child.name + ".")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


# ── values ──────────────────────────────────────────────────────────────────


def _value(text: str, type_name: str | None) -> ET.Element:
    """A ``pmdb:value`` for a FocusTracer value (``repr`` text and type name)."""
    element = ET.Element("pmdb:value")
    if type_name == "str" and text[:1] not in ("'", '"'):
        element.append(_encode(text))  # a raw string, not a repr
        return element
    try:
        decoded = ast.literal_eval(text)
    except Exception:  # noqa: BLE001 — not a literal: an object or a truncated value
        if _OBJECT_REPR.fullmatch(text.strip()):
            obj = ET.Element("pmdb:object")
            obj.text = base64.b64encode(text.strip().encode("utf-8")).decode("ascii")
            element.append(obj)
        else:
            element.append(_encode(text))
        return element
    try:
        element.append(_encode(decoded, strict=True))
    except ValueError:  # decoded text holds characters XML cannot carry: keep the repr
        element.append(_encode(text))
    return element


def _encode(v: object, strict: bool = False) -> ET.Element:
    if v is None:
        return ET.Element("pmdb:none")
    if isinstance(v, bool):
        return _leaf("pmdb:boolean", "true" if v else "false")
    if isinstance(v, int):
        return _leaf("pmdb:integer", str(v))
    if isinstance(v, float):
        return _leaf("pmdb:float", repr(v))
    if isinstance(v, (list, tuple, set, frozenset)):
        array = ET.Element("pmdb:array")
        for x in v:
            item = ET.SubElement(array, "pmdb:value")
            item.append(_encode(x, strict))
        return array
    if isinstance(v, dict):
        table = ET.Element("pmdb:table")
        for k, x in v.items():
            item = ET.SubElement(table, "pmdb:value", label=_checked(str(k), strict))
            item.append(_encode(x, strict))
        return table
    text = v if isinstance(v, str) else repr(v)
    return _leaf("pmdb:string", _checked(text, strict))


def _leaf(tag: str, text: str) -> ET.Element:
    element = ET.Element(tag)
    element.text = text
    return element


def _checked(text: str, strict: bool) -> str:
    if _XML_ILLEGAL.search(text):
        if strict:
            raise ValueError("text cannot be written in XML 1.0")
        return _xml_text(text)
    return text


def _xml_text(text: str) -> str:
    """``text`` with the characters XML 1.0 cannot hold written as backslash escapes."""
    return _XML_ILLEGAL.sub(
        lambda m: m.group().encode("unicode_escape", "backslashreplace").decode("ascii"), text)


# ── command line ────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m kio2.pmdb_export",
        description=f"Convert a FocusTracer trace.xml (TraceSchema 2.3) to a {PMDB_FORMAT}.")
    parser.add_argument("trace", help="FocusTracer trace.xml")
    parser.add_argument("-o", "--output", help="output file (default: standard output)")
    parser.add_argument("--vars", action="store_true",
                        help="also export every variable change as a labelled snap")
    parser.add_argument("--source-dir", help="where to find the traced sources, for exact method names")
    args = parser.parse_args(argv)
    try:
        text = export_pmdb(args.trace, args.output, include_vars=args.vars, source_dir=args.source_dir)
    except (OSError, ET.ParseError) as exc:
        print(f"pmdb_export: {exc}", file=sys.stderr)
        return 1
    if args.output is None:
        sys.stdout.buffer.write(text.encode("utf-8"))  # the document declares UTF-8
    return 0


if __name__ == "__main__":
    sys.exit(main())
