"""Shared tool parameter shapes."""
STRING = {"type": "string", "minLength": 1, "pattern": r"^\S+$"}
OBJECT = {"type": "object"}


def _enum(*values):
    return {"type": "string", "enum": list(values)}


def _array(items):
    return {"type": "array", "items": items, "minItems": 1}


def _params(fields, *required):
    return dict(type="object", properties=fields, required=list(required),
                additionalProperties=False)


