"""Describe a Frends Task from its C# source, and build its export Parameters.

A reader for the few constructs Task definitions use (classes, enums,
auto-properties with attributes, the Task method), not a C# parser. Given the
.cs files of one Task project and its TaskMethod ("Namespace.Class.Method"),
`describe` returns the parameter tree the Process Editor shows, and
`build_params` turns a spec's values into the export's `Parameters` object:
one key per method parameter (`input`, `options`, ...), a `{mode, value}`
cell per property, a list for an array, an object for a nested class, and
`cancellationToken: null`.
"""

import re
from typing import Any, Dict, List, Optional

from .ir import SpecError, VALID_MODES

_INTEGER = {"int", "long", "short", "uint", "ulong", "ushort", "byte", "sbyte",
            "Int32", "Int64", "Int16", "UInt32", "UInt64"}
_DISPLAY_MODE = {"text": "text", "json": "json", "xml": "xml", "sql": "sql",
                 "expression": "csharp"}


def _strip_comments(src: str) -> str:
    """Drop // and /* */ comments, keeping string literals intact."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == "@" and i + 1 < n and src[i + 1] == '"':
            j = i + 2
            while j < n:
                if src[j] == '"' and j + 1 < n and src[j + 1] == '"':
                    j += 2
                elif src[j] == '"':
                    break
                else:
                    j += 1
            out.append(src[i:j + 1])
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _block(text: str, open_at: int) -> int:
    """Index just past the brace block that opens at `open_at`."""
    depth, i, n = 0, open_at, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


_TYPE_DECL = re.compile(r"\b(class|enum|record|struct)\s+(\w+)(?:<[^>]*>)?\s*"
                        r"(?:\(([^)]*)\))?\s*(?::\s*([\w.<>, ]+?))?\s*(?:where[^{]*)?\{")
_ATTRS = r"((?:\s*\[(?:[^\[\]\"]|\"(?:\\.|[^\"\\])*\"|\[[^\]]*\])*\])*)"
_PROP = re.compile(_ATTRS + r"\s*public\s+(?:virtual\s+|override\s+|required\s+|new\s+)*"
                   r"([\w.]+(?:<[\w.<>, \[\]?]+>)?(?:\[\])?\??)\s+(\w+)\s*\{\s*get;"
                   r"[^}]*\}\s*(?:=\s*([^;]+);)?")
_ATTR = re.compile(r"\[\s*([\w.]+)\s*(?:\((.*?)\))?\s*\]", re.S)


class Source:
    """Classes and enums found in a set of C# files."""

    def __init__(self, files: Dict[str, str]):
        self.classes: Dict[str, Dict[str, Any]] = {}
        self.enums: Dict[str, List[str]] = {}
        self.text: Dict[str, str] = {}
        for path, raw in files.items():
            src = _strip_comments(raw)
            self.text[path] = src
            for m in _TYPE_DECL.finditer(src):
                kind, name, _, base = m.group(1), m.group(2), m.group(3), m.group(4)
                end = _block(src, m.end() - 1)
                body = src[m.end():end - 1]
                if kind == "enum":
                    members = []
                    for part in body.split(","):
                        part = re.sub(r"\[[^\]]*\]", "", part).strip()
                        mm = re.match(r"(\w+)", part)
                        if mm:
                            members.append(mm.group(1))
                    self.enums.setdefault(name, members)
                else:
                    self.classes.setdefault(name, {
                        "base": (base or "").split(",")[0].strip().split("<")[0] or None,
                        "body": _top_level(body)})

    def properties(self, cls: str, seen=None) -> List[Dict[str, Any]]:
        info = self.classes.get(cls)
        if info is None:
            return []
        seen = seen or set()
        if cls in seen:
            return []
        seen.add(cls)
        props = []
        if info["base"] and info["base"] in self.classes:
            props.extend(self.properties(info["base"], seen))
        for m in _PROP.finditer(info["body"]):
            attrs = {}
            for a in _ATTR.finditer(m.group(1) or ""):
                attrs[a.group(1).split(".")[-1].replace("Attribute", "")] = (a.group(2) or "").strip()
            props.append({"name": m.group(3), "type": m.group(2).strip(),
                          "attrs": attrs, "init": (m.group(4) or "").strip()})
        return props


def _top_level(body: str) -> str:
    """The body with nested type declarations blanked out, so a nested class's
    properties are not read as the outer class's."""
    out, i = [], 0
    for m in _TYPE_DECL.finditer(body):
        if m.start() < i:
            continue
        out.append(body[i:m.start()])
        i = _block(body, m.end() - 1)
    out.append(body[i:])
    return "".join(out)


def find_method(src: Source, task_method: str):
    """-> [(param name, type)] of the Task method, CancellationToken included."""
    parts = task_method.split(".")
    cls, meth = parts[-2], parts[-1]
    for text in src.text.values():
        for m in re.finditer(r"\b(?:static\s+)?class\s+" + re.escape(cls) + r"\b[^{]*\{", text):
            body = text[m.end():_block(text, m.end() - 1)]
            mm = re.search(r"public\s+(?:(?:async|static)\s+){1,2}[^(=;{]*?\b"
                           + re.escape(meth) + r"\s*\(", body)
            if not mm:
                continue
            depth, j = 1, mm.end()
            while j < len(body) and depth:
                depth += {"(": 1, ")": -1}.get(body[j], 0)
                j += 1
            plist = body[mm.end():j - 1]
            out = []
            for p in _split_top(plist):
                p = re.sub(r"\[[^\]]*\]", "", p).strip()
                p = p.split("=")[0].strip()
                if not p:
                    continue
                typ, name = p.rsplit(None, 1)
                out.append((name, typ.strip()))
            return out
    raise SpecError(f"Task method {task_method!r} not found in the source")


def _split_top(s: str) -> List[str]:
    out, depth, cur = [], 0, []
    for c in s:
        if c in "<([":
            depth += 1
        elif c in ">)]":
            depth -= 1
        if c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    out.append("".join(cur))
    return out


def _literal(arg: str, src: Source, enum: Optional[str]):
    """The value a DefaultValue argument or an initializer stands for."""
    a = arg.strip()
    if not a:
        return None
    if a.startswith("@\"") and a.endswith('"'):
        return a[2:-1].replace('""', '"')
    if a.startswith('"') and a.endswith('"'):
        esc = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", '"': '"', "\\": "\\", "'": "'"}
        return re.sub(r"\\(.)", lambda m: esc.get(m.group(1), m.group(0)), a[1:-1])
    if a in ("true", "false"):
        return a == "true"
    if a == "null":
        return None
    if re.fullmatch(r"-?\d+[uUlL]*", a):
        return int(re.sub(r"[uUlL]", "", a))
    if re.fullmatch(r"-?\d*\.\d+[fFdDmM]?", a):
        return a.rstrip("fFdDmM")
    if enum and "." in a:
        return a.split(".")[-1]
    if "." in a and a.split(".")[0] in src.enums:
        return a.split(".")[-1]
    return a


def _elem_type(t: str) -> Optional[str]:
    t = t.rstrip("?")
    if t in ("byte[]", "Byte[]"):
        return None                 # an expression cell, not a list of rows
    if t.endswith("[]"):
        return t[:-2]
    m = re.fullmatch(r"(?:System\.Collections\.Generic\.)?(?:List|IEnumerable|IList|"
                     r"ICollection|IReadOnlyList)<(.+)>", t)
    return m.group(1).strip() if m else None


def _leaf(prop: Dict[str, Any], src: Source) -> Dict[str, Any]:
    t = prop["type"].rstrip("?").split(".")[-1]
    attrs = prop["attrs"]
    fmt = re.search(r"DataFormatString\s*=\s*\"(\w+)\"", attrs.get("DisplayFormat", ""))
    fmt = fmt.group(1).lower() if fmt else None
    enum = t if t in src.enums else None
    raw = attrs.get("DefaultValue")
    if raw is None and prop["init"] and not prop["init"].startswith("new"):
        raw = prop["init"]
    dflt = _literal(raw, src, enum) if raw is not None else None
    if enum:
        members = src.enums[enum]
        return {"kind": "leaf", "mode": "select",
                "value": dflt if dflt in members else (members[0] if members else ""),
                "options": members}
    if t in ("bool", "Boolean"):
        return {"kind": "leaf", "mode": "toggle", "value": bool(dflt) if dflt is not None else False}
    if t in _INTEGER:
        return {"kind": "leaf", "mode": "integer",
                "value": dflt if isinstance(dflt, int) else 0}
    mode = _DISPLAY_MODE.get(fmt) if fmt else None
    if t in ("string", "String"):
        mode = mode or "text"
    else:
        mode = mode or "csharp"
    value = "" if dflt is None else (str(dflt).lower() if isinstance(dflt, bool) else str(dflt))
    return {"kind": "leaf", "mode": mode, "value": value}


def describe_type(t: str, src: Source, depth: int = 0) -> Dict[str, Any]:
    elem = _elem_type(t)
    if elem is not None:
        return {"kind": "list", "item": describe_type(elem, src, depth + 1)}
    name = t.rstrip("?").split(".")[-1]
    if name in src.classes and depth < 6:
        return {"kind": "object", "fields": [
            (p["name"], _describe_prop(p, src, depth + 1))
            for p in src.properties(name)]}
    return _leaf({"type": t, "attrs": {}, "init": ""}, src)


def _describe_prop(p: Dict[str, Any], src: Source, depth: int) -> Dict[str, Any]:
    elem = _elem_type(p["type"])
    if elem is not None:
        return {"kind": "list", "item": describe_type(elem, src, depth + 1)}
    name = p["type"].rstrip("?").split(".")[-1]
    if name in src.classes and depth < 6:
        return {"kind": "object", "fields": [
            (q["name"], _describe_prop(q, src, depth + 1))
            for q in src.properties(name)]}
    return _leaf(p, src)


def describe(files: Dict[str, str], task_method: str) -> Dict[str, Any]:
    """-> {"method": [(param, type)], "params": [(param, node)]}"""
    src = Source(files)
    method = find_method(src, task_method)
    params = []
    for pname, ptype in method:
        if ptype.split(".")[-1] == "CancellationToken":
            params.append((pname, None))
        else:
            params.append((pname, describe_type(ptype, src)))
    return {"method": method, "params": params}


# ---------------------------------------------------------------------------
# description + spec values -> export Parameters
# ---------------------------------------------------------------------------

def _cell(node, raw, where):
    if raw is None:
        return {"mode": node["mode"], "value": node["value"]}
    if isinstance(raw, dict):
        if "mode" in raw and "value" in raw:
            return dict(raw)        # a full cell; extra editor keys kept
        if len(raw) == 1:
            (m, v), = raw.items()
            if m in VALID_MODES:
                return {"mode": m, "value": v}
        raise SpecError(f"{where}: expected a value, {{mode, value}} or "
                        f"{{<mode>: value}}, got {sorted(raw)}")
    if node["mode"] == "select" and node.get("options") and raw not in node["options"]:
        raise SpecError(f"{where}: {raw!r} is not one of {node['options']}")
    return {"mode": node["mode"], "value": raw}


def _build(node, raw, where):
    if node["kind"] == "leaf":
        return _cell(node, raw, where)
    if node["kind"] == "list":
        if raw is None:
            return []
        if isinstance(raw, dict) and len(raw) == 1 and next(iter(raw)) in VALID_MODES:
            return _cell({"mode": "csharp", "value": ""}, raw, where)
        if not isinstance(raw, list):
            raise SpecError(f"{where}: expected a list")
        return [_build(node["item"], r, f"{where}[{i}]") for i, r in enumerate(raw)]
    raw = raw or {}
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: expected a mapping of fields")
    names = [n for n, _ in node["fields"]]
    unknown = set(raw) - set(names)
    if unknown:
        raise SpecError(f"{where}: unknown field(s) {sorted(unknown)}; it has {names}")
    fields = dict(node["fields"])
    # A spec that gives every field (a lifted one) keeps its own order: Frends
    # writes the same Task's keys in more than one order.
    order = list(raw) if set(raw) == set(names) else names
    return {n: _build(fields[n], raw.get(n), f"{where}.{n}") for n in order}


def build_params(desc: Dict[str, Any], values: Dict[str, Any], where: str) -> Dict[str, Any]:
    values = values or {}
    names = [n for n, _ in desc["params"]]
    unknown = set(values) - set(names)
    if unknown:
        raise SpecError(f"{where}: unknown parameter group(s) {sorted(unknown)}; "
                        f"the Task method takes {names}")
    out = {}
    params = dict(desc["params"])
    order = list(values) + [n for n in names if n not in values] \
        if set(values) == set(names) else names
    for pname in order:
        node = params[pname]
        out[pname] = None if node is None else _build(node, values.get(pname), f"{where}.{pname}")
    return out


def shape(desc: Dict[str, Any]) -> Dict[str, Any]:
    """The key structure of a description, for comparing with a real instance."""
    def s(n):
        if n is None:
            return None
        if n["kind"] == "leaf":
            return n["mode"]
        if n["kind"] == "list":
            return []
        return {k: s(v) for k, v in n["fields"]}
    return {k: s(v) for k, v in desc["params"]}


def merge_instance(desc: Optional[Dict[str, Any]], inst: Dict[str, Any]):
    """Key set and nesting from a real shape of the Task; modes, defaults and
    allowed values from the source description where it has the same field.
    -> (description, note or None)"""
    src = {k: v for k, v in (desc or {"params": []})["params"]}
    only_src, only_inst = [], []

    def neutral(cell):
        mode = cell.get("mode") if isinstance(cell, dict) else "csharp"
        return {"kind": "leaf", "mode": mode,
                "value": {"toggle": False, "integer": 0}.get(mode, "")}

    def node(v, d, path):
        if isinstance(v, dict) and "mode" in v and "value" in v:
            if d and d["kind"] == "leaf":
                return d
            return neutral(v)
        if isinstance(v, list):
            if d and d["kind"] == "list":
                return d
            return {"kind": "list", "item": node(v[0], None, path + "[]") if v
                    else {"kind": "leaf", "mode": "csharp", "value": ""}}
        if isinstance(v, dict):
            dfields = dict(d["fields"]) if d and d["kind"] == "object" else {}
            if d and d["kind"] == "object":
                only_src.extend(f"{path}.{k}" for k in dfields if k not in v)
                only_inst.extend(f"{path}.{k}" for k in v if k not in dfields)
            return {"kind": "object", "fields": [
                (k, node(x, dfields.get(k), f"{path}.{k}")) for k, x in v.items()]}
        return neutral(None)

    params = []
    for k, v in inst.items():
        params.append((k, None if v is None else node(v, src.get(k), k)))
    note = None
    if desc and (only_src or only_inst):
        note = ("the export's shape and the source differ; the export's keys were "
                f"used. Only in the source: {only_src or 'none'}; only in the "
                f"export: {only_inst or 'none'}")
    return {"method": (desc or {}).get("method", []), "params": params}, note
