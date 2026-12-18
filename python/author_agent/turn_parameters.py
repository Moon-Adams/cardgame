"""Numeric edits shared with the native round-robin editor."""
from copy import deepcopy

from ..native_author.turn_policy_rules import apply_turn_policy, turn_policy, parameters, _entries, _FIELDS
from .creation import EditError


def edit(project, parameter_id, value):
    candidate = deepcopy(turn_policy(project))
    for key, _, owner in _entries(candidate):
        if key == parameter_id:
            if type(value) is not int:
                raise EditError("$.args.value", "请填写整数")
            owner[key] = value
            result = apply_turn_policy(project, candidate)
            if not result.ok:
                first = result.diagnostics[0]
                raise EditError(first.path, first.message)
            return result.package
    raise EditError("$.args.parameter_id", "请选择本工程轮流行动中已经启用的设置")


def summary(project, changes):
    """Summarize only these scalar edits. The existing inspector shows every change."""
    rules = (turn_policy(project) or {}).get("rules") or {}
    names = {"$.document.initialSetup.turnPolicy.rules." + path: name
             for path, name in _FIELDS.get(rules.get("kind"), ())}
    return "、".join(f"{names[c['path']]} {c['old']} → {c['new']}" for c in changes
                     if c["path"] in names and type(c["old"]) is int and type(c["new"]) is int)
