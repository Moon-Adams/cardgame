"""Typed evaluator for collection-pipeline/1 graphs with schema-checked shapes.

The caller owns snapshot selection, source order, read authorization, and
effects. This module compiles and runs the pure graph against that snapshot.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from heapq import heapify, heappop, heappush
from itertools import islice
import operator

from ..domain.errors import BusinessFailure
from ..model.identity import DefinitionRef, ObjectRef
from .expr import FixedValue, fixed_add, fixed_div, fixed_mul, fixed_sub
from .typed_operations import SAFE_INTEGER_MAX as MAX_INTEGER


BOOL = {"type": "bool"}
INTEGER = {"type": "integer"}
TEXT = {"type": "text"}
MAX_TYPE_ENTRIES = 100_000
NUMERIC = {"integer", "fixed"}
ORDERABLE = NUMERIC | {"enum"}
COMPARE = {name: getattr(operator, name) for name in ("eq", "ne", "lt", "le", "gt", "ge")}
ARITHMETIC = {
    "add": (operator.add, fixed_add), "subtract": (operator.sub, fixed_sub),
    "multiply": (operator.mul, fixed_mul), "floor_div": (operator.floordiv, fixed_div),
}
SOURCE_EXPRESSIONS = {
    "regionMembers": ("region", {"type": "ref", "refKind": "region"}),
    "attachedMarkers": ("host", None),
    "historyRecords": ("anchor", TEXT),
}
NODE_EXPRESSIONS = {
    "filter": ("condition",), "map": ("value",), "group": ("key", "domain"),
    "sum": ("key",), "order": ("key",), "distinct": ("key",), "scalar": ("value",),
}


def _fail(path, message):
    raise ValueError(f"{path}: {message}")


def _limit(path, label, count, maximum):
    if count > maximum:
        _fail(path, f"{label} {count} > {maximum}")


def _list(item):
    return {"type": "list", "item": item}


def _record(fields):
    return {"type": "record", "fields": fields}


def _bounds(typ):
    return typ.get("integerMin", -MAX_INTEGER), typ.get("integerMax", MAX_INTEGER)


def _parts(value, cls, keys):
    if isinstance(value, cls):
        parts = tuple(getattr(value, key) for key in keys)
    elif isinstance(value, Mapping) and value.keys() == set(keys):
        parts = tuple(value[key] for key in keys)
    else:
        return None
    return parts if all(isinstance(part, str) and part for part in parts) else None


def _ref(value):
    return _parts(value, ObjectRef, ("kind", "matchId", "instanceId"))


def _definition(value):
    return _parts(value, DefinitionRef, ("kind", "definitionId"))


def _check_value(value, typ, path, rows=None):
    kind = typ["type"]
    if kind == "integer":
        lo, hi = _bounds(typ)
        ok = type(value) is int and lo <= value <= hi
    elif kind == "fixed":
        ok = (isinstance(value, FixedValue) and value.scale == typ["scale"]
              and type(value.raw) is int and abs(value.raw) <= MAX_INTEGER)
    elif kind == "bool":
        ok = type(value) is bool
    elif kind == "text":
        ok = isinstance(value, str) and len(value) <= 2048
    elif kind == "enum":
        ok = value in typ["enumValues"]
    elif kind == "fieldRef":
        ok = value in typ["candidates"]
    elif kind == "ref":
        parts = _ref(value)
        ok = parts is not None and parts[0] == typ["refKind"]
    elif kind == "definitionRef":
        parts = _definition(value)
        # Batch literal bindings in the interface examples use the tagged form.
        ok = parts is not None and parts[0] in {typ["definitionKind"], "definition"}
    elif kind == "record":
        record = typ["fields"]
        ok = isinstance(value, Mapping) and value.keys() == record.keys()
        if ok:
            for name, child_type in record.items():
                _check_value(value[name], child_type, f"{path}.{name}", rows)
    elif kind == "list":
        ok = isinstance(value, list)
        if ok:
            if rows is not None:
                _limit(path, "intermediateRows", len(value), rows)
            for index, item in enumerate(value):
                _check_value(item, typ["item"], f"{path}[{index}]", rows)
    else:
        _fail(path, f"unknown value type {kind}")
    if not ok:
        _fail(path, f"expected {kind} value in declared type or range")


def _check_type(typ, path):
    if typ["type"] == "integer" and _bounds(typ)[0] > _bounds(typ)[1]:
        _fail(path, "integerMin exceeds integerMax")
    if typ["type"] == "record":
        for name, item in typ["fields"].items():
            _check_type(item, f"{path}.{name}")
    if typ["type"] == "list":
        _check_type(typ["item"], path + ".item")


def _join(a, b, path):
    """Common connection type, with the union of compatible integer ranges."""
    if a is b or a is None or b is None:
        return b if a is None else a
    kind = a["type"]
    if kind == b["type"]:
        if kind == "integer" and a.get("unit") == b.get("unit"):
            lo = min(_bounds(a)[0], _bounds(b)[0])
            hi = max(_bounds(a)[1], _bounds(b)[1])
            result = {k: v for k, v in a.items() if k not in ("integerMin", "integerMax")}
            if lo > -MAX_INTEGER:
                result["integerMin"] = lo
            if hi < MAX_INTEGER:
                result["integerMax"] = hi
            return result
        if kind == "list":
            return _list(_join(a["item"], b["item"], path))
        if kind == "record" and a["fields"].keys() == b["fields"].keys():
            return _record({k: _join(a["fields"][k], b["fields"][k], f"{path}.{k}")
                            for k in a["fields"]})
        if a == b:
            return a
    _fail(path, f"incompatible types {a} and {b}")


def _type_entries(typ, path, sizes=None):
    """Count entries after serialization while visiting shared type objects once."""
    if typ is None:
        _fail(path, "cannot infer element type of empty collection")
    if sizes is None:
        sizes = {}
    if id(typ) not in sizes:
        children = typ["fields"].values() if typ["type"] == "record" else ()
        if typ["type"] == "list":
            children = (typ["item"],)
        size = 1 + sum(_type_entries(child, path, sizes) for child in children)
        _limit(path, "type entries", size, MAX_TYPE_ENTRIES)
        sizes[id(typ)] = size
    return sizes[id(typ)]


def _column(typ, name, path):
    if typ is None or typ["type"] != "record" or name not in typ["fields"]:
        _fail(path, f"unknown record field {name}")
    return typ["fields"][name]


def _item(typ, path):
    if typ is None or typ["type"] != "list":
        _fail(path, "expected list input")
    return typ["item"]


def _lookup(table, name, path):
    if name not in table:
        _fail(path, f"unknown or unavailable name {name}")
    return table[name]


@dataclass(frozen=True)
class _Types:
    parameters: dict
    field_type: Callable | None
    nodes: dict = field(default_factory=dict)
    row: dict | None = None
    outer: dict | None = None
    local: dict = field(default_factory=dict)


@dataclass(frozen=True)
class _Values:
    run: _Run
    nodes: dict
    row: object = None
    outer: object = None
    local: dict = field(default_factory=dict)


@dataclass(frozen=True)
class _Expr:
    typ: dict | None
    get: Callable


def _literal(value, expected, path):
    if expected is not None:
        kind = expected["type"]
        if kind == "fixed" and type(value) is int:
            value = FixedValue(value, expected["scale"])
        if kind == "list" and isinstance(value, list):
            value = [_literal(item, expected["item"], path)[1] for item in value]
        if kind == "record" and isinstance(value, dict) and value.keys() == expected["fields"].keys():
            value = {name: _literal(item, expected["fields"][name], f"{path}.{name}")[1]
                     for name, item in value.items()}
        _check_value(value, expected, path)
        return expected, value
    if type(value) is bool:
        return BOOL, value
    if type(value) is int:
        _check_value(value, INTEGER, path)
        return {"type": "integer", "integerMin": value, "integerMax": value}, value
    if isinstance(value, str):
        return TEXT, value
    if isinstance(value, list):
        item_type = None
        for item in value:
            item_type = _join(item_type, _literal(item, None, path)[0], path)
        return _list(item_type), value
    if isinstance(value, dict) and value:
        if ref := _ref(value):
            return {"type": "ref", "refKind": ref[0]}, value
        if (definition := _definition(value)) and definition[0] != "definition":
            return {"type": "definitionRef", "definitionKind": definition[0]}, value
        return _record({key: _literal(item, None, path)[0] for key, item in value.items()}), value
    _fail(path, "literal needs a declared value type")


def _expression(expr, types, path, expected=None):
    def sub(child, child_path, hint=None):
        return _expression(child, types, f"{path}.{child_path}", hint)

    if "literal" in expr:
        typ, value = _literal(expr["literal"], expected, path)
        return _Expr(typ, lambda env: value)
    for key, table, get in (
        ("param", types.parameters, lambda env: env.run.parameters),
        ("local", types.local, lambda env: env.local),
        ("node", types.nodes, lambda env: env.nodes),
    ):
        if key in expr:
            name = expr[key]
            return _Expr(_lookup(table, name, path), lambda env: get(env)[name])
    for key, typ, attr in (("row", types.row, "row"), ("outerRow", types.outer, "outer")):
        if key in expr:
            name = expr[key]
            if typ is None:
                _fail(path, f"{key} outside row scope")
            if name == []:
                return _Expr(typ, lambda env: getattr(env, attr))
            return _Expr(_column(typ, name, path), lambda env: getattr(env, attr)[name])

    if "record" in expr:
        hints = expected["fields"] if expected and expected["type"] == "record" else {}
        fields = {key: sub(child, key, hints.get(key)) for key, child in expr["record"].items()}
        return _work(_record({key: child.typ for key, child in fields.items()}), path,
                     lambda env: {key: child.get(env) for key, child in fields.items()})
    if "get" in expr:
        part = expr["get"]
        base = sub(part["from"], "get.from")
        name = part["field"]
        return _work(_column(base.typ, name, path), path, lambda env: base.get(env)[name])
    if "read" in expr:
        part = expr["read"]
        receiver = sub(part["receiver"], "read.receiver")
        name = part["field"]
        if receiver.typ["type"] != "ref":
            _fail(path, "read receiver must be an instance ref")
        typ = types.field_type(receiver.typ["refKind"], name) if types.field_type else None
        if typ is None:
            _fail(path, f"unknown or unavailable field {receiver.typ['refKind']}.{name}")
        _check_type(typ, path)

        def read(env):
            receiver_value = receiver.get(env)
            value = _call(path, env.run.read, receiver_value, name)
            _check_value(value, typ, path, env.run.limits["intermediateRows"])
            return value

        return _work(typ, path, read)
    return _operation(expr["op"], expr["args"], sub, path, expected)


def _work(typ, path, fn):
    def get(env):
        env.run.charge(path)
        return fn(env)

    return _Expr(typ, get)


def _operation(op, args, sub, path, expected):
    def arg(index, hint=None):
        return sub(args[index], f"args[{index}]", hint)

    def boolean(index):
        value = arg(index, BOOL)
        _join(value.typ, BOOL, path)
        return value.get

    if op == "if":
        cond = boolean(0)
        yes, no = _pair(args, 1, 2, arg, expected)
        return _work(_join(yes.typ, no.typ, path), path,
                     lambda env: (yes if cond(env) else no).get(env))
    if op in {"and", "or", "not"}:
        conditions = [boolean(index) for index in range(len(args))]
        if op == "not":
            return _work(BOOL, path, lambda env: not conditions[0](env))
        combine = all if op == "and" else any
        return _work(BOOL, path, lambda env: combine(test(env) for test in conditions))
    if op in {"first", "last", "length"}:
        items = arg(0, _list(expected) if op != "length" and expected else None)
        item = _item(items.typ, path)
        if op == "length":
            return _work(INTEGER, path, lambda env: len(items.get(env)))

        def at_end(env):
            values = items.get(env)
            if not values:
                _fail(path, f"{op} of empty list")
            return values[0 if op == "first" else -1]

        return _work(item, path, at_end)

    left, right = _pair(args, 0, 1, arg, _literal_hint(expected) if op in ARITHMETIC else None,
                        prefer_peer=op in ARITHMETIC)
    typ = _join(left.typ, right.typ, path)
    kind = typ["type"]
    if op in COMPARE:
        allowed = kind not in {"record", "list"} if op in {"eq", "ne"} else kind in ORDERABLE
        if not allowed:
            _fail(path, f"{op} does not support {kind}")
        compare = COMPARE[op]
        convert = _identity_key if op in {"eq", "ne"} else _order_key
        return _work(BOOL, path, lambda env: compare(
            convert(left.get(env), typ), convert(right.get(env), typ)))
    if op not in ARITHMETIC or kind not in NUMERIC:
        _fail(path, f"{op} requires compatible numbers")
    if kind == "fixed" and op == "multiply":
        typ = {**typ, "scale": typ["scale"] * 2}
        _limit(path, "scale", typ["scale"], 18)
    if kind == "integer":
        typ = {k: v for k, v in typ.items() if k not in ("integerMin", "integerMax")}
    operation = ARITHMETIC[op][kind == "fixed"]

    def arithmetic(env):
        a, b = left.get(env), right.get(env)
        try:
            result = operation(a, b)
        except (ZeroDivisionError, BusinessFailure) as error:
            _fail(path, str(error) or "division by zero")
        _check_value(result, typ, path)
        return result

    return _work(typ, path, arithmetic)


def _pair(args, a, b, arg, expected, *, prefer_peer=False):
    if expected is not None and (not prefer_peer or all("literal" in args[i] for i in (a, b))):
        return arg(a, expected), arg(b, expected)
    if "literal" in args[a] and "literal" not in args[b]:
        right = arg(b)
        return arg(a, _literal_hint(right.typ)), right
    left = arg(a)
    if "literal" in args[b] and "literal" not in args[a]:
        return left, arg(b, _literal_hint(left.typ))
    return left, arg(b)


def _literal_hint(typ):
    # A boundary such as count > 0 can compare against a number outside
    # the producer's interval without claiming that number is a producer value.
    if typ is None:
        return None
    if typ["type"] == "integer":
        return {k: v for k, v in typ.items() if k not in ("integerMin", "integerMax")}
    if typ["type"] == "list":
        return _list(_literal_hint(typ["item"]))
    if typ["type"] == "record":
        return _record({k: _literal_hint(v) for k, v in typ["fields"].items()})
    return typ


def _identity_key(value, typ):
    kind = typ["type"]
    if kind == "ref":
        return _ref(value)
    if kind == "definitionRef":
        return (typ["definitionKind"], _definition(value)[1])
    if kind == "fixed":
        return value.raw
    if kind == "record":
        return tuple(_identity_key(value[name], child) for name, child in typ["fields"].items())
    if kind == "list":
        return tuple(_identity_key(item, typ["item"]) for item in value)
    return value


def _order_key(value, typ):
    if typ["type"] == "enum":
        return typ["enumValues"].index(value)
    if typ["type"] == "record":
        return tuple(_order_key(value[name], child) for name, child in typ["fields"].items())
    return _identity_key(value, typ)


def _check_order(typ, path):
    if typ["type"] == "record":
        for name, child in typ["fields"].items():
            _check_order(child, f"{path}.{name}")
    elif typ["type"] not in ORDERABLE:
        _fail(path, "order requires integers, fixed values or ordered enums")


def _expressions(node):
    kind = node["kind"]
    if kind == "source":
        spec = node["source"]
        if spec["kind"] in SOURCE_EXPRESSIONS:
            name, _ = SOURCE_EXPRESSIONS[spec["kind"]]
            yield spec[name]
    else:
        for key in NODE_EXPRESSIONS.get(kind, ()):
            if key in node:
                yield node[key]


def _references(expr):
    if "node" in expr:
        yield expr["node"]
    for key, child in (
        ("record", lambda: expr["record"].values()),
        ("args", lambda: expr["args"]),
        ("get", lambda: (expr["get"]["from"],)),
        ("read", lambda: (expr["read"]["receiver"],)),
    ):
        if key in expr:
            for value in child():
                yield from _references(value)


def _topology(nodes, prefix):
    incoming = {}
    outgoing = {name: [] for name in nodes}
    for name, node in nodes.items():
        dependencies = {dep for expr in _expressions(node) for dep in _references(expr)}
        if "input" in node:
            dependencies.add(node["input"])
        for dep in sorted(dependencies):
            if dep not in nodes:
                _fail(prefix + name, f"unknown node {dep}")
            outgoing[dep].append(name)
        incoming[name] = len(dependencies)
    ready = [name for name, count in incoming.items() if count == 0]
    heapify(ready)
    order = []
    while ready:
        name = heappop(ready)
        order.append(name)
        for child in outgoing[name]:
            incoming[child] -= 1
            if not incoming[child]:
                heappush(ready, child)
    if len(order) != len(nodes):
        name = min(name for name, count in incoming.items() if count)
        _fail(prefix + name, "node dependency cycle")
    return order


@dataclass(frozen=True)
class _Node:
    typ: dict
    get: Callable


@dataclass(frozen=True)
class _Graph:
    nodes: dict
    outputs: dict

    def run(self, run, outer=None):
        values = {}
        env = _Values(run, values, outer=outer)
        for name, node in self.nodes.items():
            values[name] = node.get(env)
        return {port: values[name] for port, name in self.outputs.items()}

    def output_types(self):
        return {port: self.nodes[name].typ for port, name in self.outputs.items()}


def _compile_graph(graph, types, prefix):
    nodes = {}
    for node in graph["nodes"]:
        name = node["id"]
        if name in nodes:
            _fail(prefix + name, "duplicate node id")
        nodes[name] = node
    typed = {}
    sizes = {}
    total = 0
    for name in _topology(nodes, prefix):
        path = prefix + name
        node = _compile_node(nodes[name], types, path)
        total += _type_entries(node.typ, path, sizes)
        _limit(path, "graph type entries", total, MAX_TYPE_ENTRIES)
        types.nodes[name] = node.typ
        typed[name] = node
    for port, name in graph["outputs"].items():
        _lookup(typed, name, f"{prefix}outputs.{port}")
    return _Graph(typed, graph["outputs"])


def _compile_node(node, types, path):
    kind = node["kind"]
    if kind == "source":
        typ, get = _compile_source(node, types, path)
    elif kind == "scalar":
        declared = node.get("resultType")
        if declared is not None:
            _check_type(declared, path + ".resultType")
        expr = _expression(node["value"], types, path + ".value", declared)
        typ = expr.typ
        if declared is not None:
            _join(typ, declared, path + ".resultType")
            typ = declared

        def get(env):
            value = expr.get(env)
            _check_value(value, typ, path, env.run.limits["intermediateRows"])
            return value
    elif kind in NODE_EXPRESSIONS or kind == "count":
        typ, get = _compile_collection_node(node, types, path)
    else:
        _fail(path, f"unknown node kind {kind}")

    def visit(env):
        env.run.charge(path)
        return get(env)

    return _Node(typ, visit)


def _compile_source(node, types, path):
    spec = node["source"]
    kind = spec["kind"]
    item = node["itemType"]
    _check_type(item, path + ".itemType")
    if kind in SOURCE_EXPRESSIONS:
        name, required = SOURCE_EXPRESSIONS[kind]
        expr = _expression(spec[name], types, f"{path}.source.{name}", required)
        if required is not None:
            _join(expr.typ, required, f"{path}.source.{name}")
        elif expr.typ["type"] != "ref":
            _fail(path + ".source.host", "expected instance ref")
    elif kind == "participants":
        name = expr = None
    else:
        _fail(path + ".source", f"unknown source kind {kind}")

    def get(env):
        request = {**spec, "itemType": item}
        if expr is not None:
            request[name] = expr.get(env)
        return env.run.load(node, request, path)

    return _list(item), get


def _compile_collection_node(node, types, path):
    name, kind = node["input"], node["kind"]
    input_type = types.nodes[name]
    row_type = _item(input_type, path + ".input")
    row_types = replace(types, row=row_type)
    if kind == "count":
        def count(env):
            items = env.nodes[name]
            for _ in items:
                env.run.charge(path)
            return len(items)

        return INTEGER, count
    if kind == "map":
        graph = None
        if "subgraph" in node:
            graph = _compile_graph(node["subgraph"], _Types(
                parameters=types.parameters, field_type=types.field_type, outer=row_type),
                path + "/")
            row_types = replace(row_types, local=graph.output_types())
        expr = _expression(node["value"], row_types, path + ".value")

        def project(env):
            if graph is not None:
                env = replace(env, local=graph.run(env.run, env.row))
            return expr.get(env)

        return _list(expr.typ), lambda env: _map_filter(env, node, path, project)
    if kind == "filter":
        condition = _expression(node["condition"], row_types, path + ".condition", BOOL)
        _join(condition.typ, BOOL, path + ".condition")
        return input_type, lambda env: _map_filter(env, node, path, condition.get)

    key_hint = _literal_hint(node["valueType"]) if kind == "sum" else None
    key = _expression(node["key"], row_types, path + ".key", key_hint)
    _type_entries(key.typ, path + ".key")
    if kind == "group":
        domain = None
        if "domain" in node:
            domain = _expression(node["domain"], types, path + ".domain",
                                 _list(_literal_hint(key.typ)))
        group_key = _join(key.typ, _item(domain.typ, path + ".domain"), path) if domain else key.typ
        typ = _list(_record({"key": group_key, "members": input_type}))
        return typ, lambda env: _group(env, node, path, key, domain)
    if kind == "sum":
        typ = node["valueType"]
        _check_type(typ, path + ".valueType")
        if typ["type"] not in NUMERIC:
            _fail(path + ".valueType", "sum requires a numeric type")
        _join(key.typ, typ, path + ".key")
        return typ, lambda env: _sum(env, node, path, key, typ)
    if kind == "order":
        _check_order(key.typ, path + ".key")
        return input_type, lambda env: _order(env, node, path, key)
    return input_type, lambda env: _distinct(env, node, path, key)


def _call(path, callback, *args):
    try:
        return callback(*args)
    except (ValueError, LookupError, BusinessFailure) as error:
        _fail(path, str(error))


class _Run:
    def __init__(self, limits, parameters, source, read):
        self.limits = limits
        self.parameters = parameters
        self.source = source
        self.read = read
        self.operations = self.source_rows = 0
        self.per_path = {}

    def charge(self, path):
        _limit(path, "operations", self.operations + 1, self.limits["operations"])
        self.operations += 1

    def load(self, node, request, path):
        items = _call(path, self.source, request, self.parameters)
        if not isinstance(items, list):
            _fail(path, "source must return a list")
        size = len(items)
        _limit(path, "source limit", size, node["limit"])
        if request["kind"] == "historyRecords":
            _limit(path, "history maximum", size, request["maximum"])
        total = size + self.per_path.get(path, 0)
        if "totalLimit" in node:
            _limit(path, "totalLimit", total, node["totalLimit"])
        _limit(path, "sourceRows", self.source_rows + size, self.limits["sourceRows"])
        self.per_path[path] = total
        self.source_rows += size
        for index, item in enumerate(items):
            self.charge(path)
            _check_value(item, node["itemType"], f"{path}[{index}]", self.limits["intermediateRows"])
        return list(items)

    def cap(self, path, node, count):
        _limit(path, "node limit", count, node["limit"])
        _limit(path, "intermediateRows", count, self.limits["intermediateRows"])


def _rows(env, node, path, expr):
    for item in env.nodes[node["input"]]:
        env.run.charge(path)
        yield item, expr(replace(env, row=item))


def _map_filter(env, node, path, expr):
    result = []
    for item, projected in _rows(env, node, path, expr):
        if node["kind"] == "filter":
            if not projected:
                continue
            projected = item
        env.run.cap(path, node, len(result) + 1)
        if isinstance(projected, list):
            _limit(path, "intermediateRows", len(projected), env.run.limits["intermediateRows"])
        result.append(projected)
    return result


def _group(env, node, path, key, domain):
    groups = {}

    def add(identity, value):
        env.run.charge(path)
        env.run.cap(path, node, len(groups) + 1)
        _limit(path, "groups", len(groups) + 1, env.run.limits["groups"])
        group = groups[identity] = {"key": value, "members": []}
        return group

    if domain is not None:
        for value in domain.get(env):
            env.run.charge(path)
            identity = _identity_key(value, key.typ)
            if identity in groups:
                _fail(path + ".domain", "duplicate group domain key")
            add(identity, value)
    for item, value in _rows(env, node, path, key.get):
        identity = _identity_key(value, key.typ)
        if identity not in groups:
            if domain is not None:
                _fail(path + ".domain", "row key outside group domain")
            add(identity, value)
        members = groups[identity]["members"]
        _limit(path, "group members/intermediateRows", len(members) + 1,
               env.run.limits["intermediateRows"])
        members.append(item)
    return list(groups.values())


def _sum(env, node, path, key, typ):
    is_fixed = typ["type"] == "fixed"
    total = 0
    for _, value in _rows(env, node, path, key.get):
        total += value.raw if is_fixed else value
    result = FixedValue(total, typ["scale"]) if is_fixed else total
    _check_value(result, typ, path)
    return result


def _distinct(env, node, path, key):
    seen = set()
    result = []
    for item, value in _rows(env, node, path, key.get):
        identity = _identity_key(value, key.typ)
        if identity not in seen:
            env.run.cap(path, node, len(result) + 1)
            seen.add(identity)
            result.append(item)
    return result


def _order(env, node, path, key):
    count = len(env.nodes[node["input"]])
    env.run.cap(path, node, count)
    keyed = [(_order_key(value, key.typ), item) for item, value in _rows(env, node, path, key.get)]
    precedes = operator.le if node["direction"] == "asc" else operator.ge

    def merge_sort(items):
        if len(items) < 2:
            return items
        half = len(items) // 2
        left, right = merge_sort(items[:half]), merge_sort(items[half:])
        merged = []
        i = j = 0
        while i < len(left) and j < len(right):
            env.run.charge(path)
            if precedes(left[i][0], right[j][0]):
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1
        merged.extend(islice(left, i, None))
        merged.extend(islice(right, j, None))
        return merged

    return [item for _, item in merge_sort(keyed)]


def _compile(query, field_type):
    parameters = query["parameters"]
    for name, typ in parameters.items():
        _check_type(typ, f"parameters.{name}")
    try:
        return _compile_graph(query, _Types(parameters, field_type), "")
    except RecursionError:
        _fail(query["id"], "query expression or value type nesting exceeds evaluator capacity")


def compile_query(query, *, field_type=None):
    """Return root node types, stable topological order and output port types."""
    graph = _compile(query, field_type)
    return {"nodeTypes": {name: node.typ for name, node in graph.nodes.items()},
            "evaluationOrder": list(graph.nodes), "outputs": graph.output_types()}


def validate_query(query, *, field_type=None):
    """Check semantic connections and return the declared output port types."""
    return _compile(query, field_type).output_types()


def evaluate(query, params, source, read, *, field_type=None, meter=None):
    """Evaluate a checked graph with resolved source specs that include itemType.

    The optional meter reports charged operations for the calling batch planner.
    """
    graph = _compile(query, field_type)
    limits = query["limits"]
    parameters = query["parameters"]
    if params.keys() != parameters.keys():
        _fail("parameters", f"expected exactly {sorted(parameters)}")
    for name, typ in parameters.items():
        _check_value(params[name], typ, f"parameters.{name}", limits["intermediateRows"])
    run = _Run(limits, params, source, read)
    try:
        return graph.run(run)
    finally:
        if meter is not None:
            meter["operations"] = run.operations

