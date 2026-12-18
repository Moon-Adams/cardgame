"""Native author 1.1.0 file contract. The CLI reads an author file and its embedded PNG/JPEG bytes."""
import base64
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
import uuid

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parent
SAFE_INTEGER = 2**53 - 1
SCHEMAS = {
    "cardgame-material-package": "material-package.schema.json",
    "cardgame-rules-project": "rules-project.schema.json",
}


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(token):
    raise ValueError(f"invalid JSON number: {token}")


def read_json(text):
    return json.loads(text, object_pairs_hook=object_pairs, parse_float=Decimal,
                      parse_constant=reject_constant)


def named(value):
    return isinstance(value, str) and bool(value) and not any(c.isspace() for c in value)


def font_paths(definitions, prefix):
    """Yield paths of named-face font sizes owned by material definitions."""
    if not isinstance(definitions, list):
        return
    for index, definition in enumerate(definitions):
        if not isinstance(definition, dict) or definition.get("kind") != "material":
            continue
        if not named(definition.get("id")):
            continue
        body = definition.get("body")
        appearance = body.get("appearance") if isinstance(body, dict) else None
        if not isinstance(appearance, dict) or appearance.get("version") != "1.0.0":
            continue
        forms = appearance.get("forms")
        if not isinstance(forms, list):
            continue
        for fi, form in enumerate(forms):
            if not isinstance(form, dict) or not named(form.get("formId")):
                continue
            faces = form.get("faces")
            if isinstance(faces, list):
                for ni, face in enumerate(faces):
                    if (isinstance(face, dict) and named(face.get("faceId"))
                            and isinstance(face.get("style"), dict)):
                        yield prefix + (index, "body", "appearance", "forms", fi,
                                        "faces", ni, "style", "fontSize")


def font_number(value, path):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{path}: fontSize must be a positive number")
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite() or not 0 < number <= SAFE_INTEGER:
        raise ValueError(f"{path}: fontSize outside the supported positive range")
    # An old browser writes its shortest round-tripping decimal. Compare values
    # before formatting so a more precise input never silently changes on import.
    browser_value = Decimal(repr(float(number)))
    if browser_value != number:
        raise ValueError(f"{path}: fontSize cannot round-trip through a browser number")
    token = format(browser_value, "f")
    return token.rstrip("0").rstrip(".") if "." in token else token


def canonical_text(value, allowed_fonts, path=()):
    if path in allowed_fonts:
        return font_number(value, path)
    if isinstance(value, dict):
        items = []
        for key in sorted(value):
            name = json.dumps(key, ensure_ascii=False)
            items.append(name + ":" + canonical_text(value[key], allowed_fonts, path + (key,)))
        return "{" + ",".join(items) + "}"
    if isinstance(value, list):
        return "[" + ",".join(canonical_text(item, allowed_fonts, path + (index,))
                              for index, item in enumerate(value)) + "]"
    if isinstance(value, (float, Decimal)):
        raise ValueError(f"{path}: decimal outside material face fontSize")
    if isinstance(value, int) and abs(value) > SAFE_INTEGER:
        raise ValueError(f"{path}: integer outside safe range")
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def identity(package):
    files = [{k: item[k] for k in ("packagePath", "mediaType", "contentDigest")}
             for item in package["files"]]
    files.sort(key=lambda item: item["packagePath"].encode("utf-8"))
    payload = {key: package[key] for key in ("materials", "assets", "dependencies")}
    payload["files"] = files
    allowed = set(font_paths(payload["materials"], ("materials",)))
    canonical = canonical_text(payload, allowed).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def unique(items, key):
    if not isinstance(items, list):
        raise ValueError(f"{key}: expected a list of entries")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get(key), str):
            raise ValueError(f"missing or invalid {key}")
        value = item[key]
        if value in seen:
            raise ValueError(f"duplicate {key}: {value}")
        seen.add(value)


def check_package(package):
    for collection, key in (("materials", "id"), ("assets", "assetId"), ("files", "packagePath")):
        unique(package[collection], key)
    files = {item["packagePath"]: item for item in package["files"]}
    for path, item in files.items():
        if "\\" in path or ":" in path or any(part in ("", ".", "..") for part in path.split("/")):
            raise ValueError(f"unsafe packagePath: {path}")
        raw = base64.b64decode(item["dataBase64"], validate=True)
        if base64.b64encode(raw).decode("ascii") != item["dataBase64"]:
            raise ValueError(f"noncanonical base64: {path}")
        if "sha256:" + hashlib.sha256(raw).hexdigest() != item["contentDigest"]:
            raise ValueError(f"digest: {path}")
        signature = b"\x89PNG\r\n\x1a\n" if item["mediaType"] == "image/png" else b"\xff\xd8\xff"
        if not raw.startswith(signature):
            raise ValueError(f"image signature: {path}")
    assets = {asset["assetId"] for asset in package["assets"]}
    for asset in package["assets"]:
        item = files.get(asset["packagePath"])
        if item is None or any(item[k] != asset[k] for k in ("mediaType", "contentDigest")):
            raise ValueError("asset/file mismatch: " + asset["assetId"])
    for material in package["materials"]:
        appearance = material["body"].get("appearance")
        if appearance is None:
            continue
        if not isinstance(appearance, dict) or appearance.get("version") != "1.0.0" or not isinstance(appearance.get("forms"), list):
            raise ValueError("unsupported appearance: " + material["id"])
        unique(appearance["forms"], "formId")
        for form in appearance["forms"]:
            unique(form.get("faces"), "faceId")
            for face in form["faces"]:
                style = face.get("style", {})
                if not isinstance(style, dict):
                    raise ValueError(f"{material['id']}/{form['formId']}/{face['faceId']}: invalid style")
                asset = style.get("imageAssetId")
                if asset is not None and asset not in assets:
                    raise ValueError(f"unknown imageAssetId: {asset}")


def validate(document):
    if not isinstance(document, dict) or document.get("format") not in SCHEMAS:
        raise ValueError("unknown native author format")
    schema = json.loads((ROOT / SCHEMAS[document["format"]]).read_text(encoding="utf-8"))
    try:
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(document)
    except ValidationError as error:
        raise ValueError(f"{error.json_path}: {error.message}") from error
    if document["format"] == "cardgame-material-package":
        allowed = set(font_paths(document["materials"], ("materials",)))
        check_package(document)
    else:
        allowed = set(font_paths(document["document"].get("definitions"), ("document", "definitions")))
        imports = document["materialImports"]
        unique(imports, "importId")
        for index, item in enumerate(imports):
            allowed.update(font_paths(item["materials"], ("materialImports", index, "materials")))
            if uuid.UUID(item["importId"]).version != 4:
                raise ValueError(f"materialImports[{index}].importId: UUID v4 required")
            check_package(item)
            if item["contentDigest"] != identity(item):
                raise ValueError(f"materialImports[{index}].contentDigest: snapshot digest mismatch")
    canonical_text(document, allowed).encode("utf-8")


def main(path):
    validate(read_json(Path(path).read_text(encoding="utf-8")))
    print("PASS", path)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (ValueError, TypeError, KeyError, OSError) as error:
        print("FAIL", error, file=sys.stderr)
        sys.exit(1)
