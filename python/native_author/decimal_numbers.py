"""native-author/1.1.0 的十进制词法与字号约定（M029 第 1 项基础）。

依据（**先读契约再写代码**）：
- `packages/contracts/schema/native-author/1.1.0/README.md`；
- 参考实现 `1.1.0/validate.py` 的 `read_json` / `font_number` / `canonical_text` / `identity`；
- 对照值 `1.1.0/examples/vectors.json`。

要点：
1. 文件按 **JSON 十进制字面值**读取：`parse_float=Decimal`，`parse_constant` 拒绝
   `NaN`/`Infinity`，重复键不悄悄取末值。
2. **只有**三处字号可以写小数：物料包 `materials[k]`、快照 `materialImports[s].materials[k]`、
   规则原文 `document.definitions[k]`（`kind=material`、`appearance.version == "1.0.0"`），
   定位是 `…body.appearance.forms[i].faces[j].style.fontSize`。**其他位置的分数照旧报错。**
3. 字号必须 `> 0`、`<= 9007199254740991`，且能**经浏览器最短往返十进制**表示
   （`Decimal(repr(float(n))) == n`），否则报**原字段**。
4. 摘要里字号按**无指数**十进制写，去掉末尾零与多余小数点：
   `12.5` / `12.50` / `1.25e1` 都写成 `12.5`；整数 12 仍写成 `12`（与 1.0.0 摘要一致）。
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any, Iterable

SAFE_INTEGER = 2 ** 53 - 1


class DecimalLexemeError(ValueError):
    """十进制字面量不合 1.1.0 约定；`path` 指向原字段。"""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: set[str] = set()
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            # 重复键不做"取末值"的猜测（与严格读入一致）
            raise DecimalLexemeError(f"$.{key}", "同一对象里出现重复键")
        seen.add(key)
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise DecimalLexemeError(token, "不接受 NaN / Infinity 之类的非标准常量")


def read_json(text: str) -> Any:
    """保留十进制词法精度地读 JSON（小数解析成 `Decimal`，不先转 float）。"""
    return json.loads(text, object_pairs_hook=_pairs,
                      parse_float=Decimal, parse_constant=_reject_constant)


def _named(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and not any(
        one.isspace() for one in value)


def font_paths(definitions: Any, prefix: tuple = ()) -> set[tuple]:
    """列出**material 定义命名面**的字号路径（三处载体都用这一套定位）。"""
    found: set[tuple] = set()
    if not isinstance(definitions, list):
        return found
    for index, definition in enumerate(definitions):
        if not isinstance(definition, dict) or \
                definition.get("kind") != "material":
            continue
        if not _named(definition.get("id")):
            continue
        body = definition.get("body")
        appearance = body.get("appearance") if isinstance(body, dict) else None
        if not isinstance(appearance, dict) or \
                appearance.get("version") != "1.0.0":
            continue
        forms = appearance.get("forms")
        if not isinstance(forms, list):
            continue
        for form_index, form in enumerate(forms):
            if not isinstance(form, dict) or not _named(form.get("formId")):
                continue
            faces = form.get("faces")
            if not isinstance(faces, list):
                continue
            for face_index, face in enumerate(faces):
                if (isinstance(face, dict) and _named(face.get("faceId"))
                        and isinstance(face.get("style"), dict)):
                    found.add(prefix + (index, "body", "appearance", "forms",
                                        form_index, "faces", face_index,
                                        "style", "fontSize"))
    return found


def font_number(value: Any, path: str) -> str:
    """校验一个字号值并返回**摘要用的十进制文本**。"""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise DecimalLexemeError(path, "fontSize 必须是正数")
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite() or not 0 < number <= SAFE_INTEGER:
        raise DecimalLexemeError(path, "fontSize 超出支持的正数范围")
    browser = Decimal(repr(float(number)))
    if browser != number:
        raise DecimalLexemeError(
            path, "fontSize 无法经浏览器最短往返表示（读回会变成别的值）")
    token = format(browser, "f")
    return token.rstrip("0").rstrip(".") if "." in token else token


def _join_path(path: tuple) -> str:
    """把路径元组写成 `$.materials[0].body.appearance.forms[0]...fontSize`。"""
    text = "$"
    for step in path:
        if isinstance(step, int):
            text += f"[{step}]"
        else:
            text += f".{step}"
    return text


def geometry_paths(document: dict) -> set[tuple]:
    """**1.2.0 才用**：`presentation.elements[i]` 的 `x/y/width/height` 路径。

    只列这四个键；`zIndex` **不在此列**（1.2.0 明确它仍是整数）。
    """
    found: set[tuple] = set()
    presentation = document.get("presentation")
    if not isinstance(presentation, dict):
        return found
    elements = presentation.get("elements")
    if not isinstance(elements, list):
        return found
    for index, element in enumerate(elements):
        if not isinstance(element, dict):
            continue
        for key in ("x", "y", "width", "height"):
            if key in element:
                found.add(("presentation", "elements", index, key))
    return found


def geometry_number(value: Any, path: str) -> str:
    """校验一个**几何**值并返回摘要用的十进制文本（1.2.0）。

    - 只接受二进制安全的数：绝对值 ≤ `SAFE_INTEGER`；
    - **双精度往返后最短十进制必须数值相等**（与字号同口径）；
    - 正负与"宽高须为正"由 schema 管，这里只管数值本身。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise DecimalLexemeError(path, "几何值必须是数")
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite() or abs(number) > SAFE_INTEGER:
        raise DecimalLexemeError(path, "几何值超出支持范围")
    browser = Decimal(repr(float(number)))
    if browser != number:
        raise DecimalLexemeError(
            path, "几何值无法经浏览器最短往返表示（读回会变成别的值）")
    return str(number)


def canonical_text(value: Any, allowed_fonts: Iterable[tuple],
                   path: tuple = (),
                   allowed_geometry: Iterable[tuple] = ()) -> str:
    """摘要用的规范化文本：字号按字号规则，**1.2.0 的几何**按几何规则，
    其他位置的分数照旧报错。
    """
    allowed = allowed_fonts
    if path in allowed:
        return font_number(value, _join_path(path))
    if path in allowed_geometry:
        return geometry_number(value, _join_path(path))
    if isinstance(value, dict):
        items = []
        for key in sorted(value):
            name = json.dumps(key, ensure_ascii=False)
            items.append(name + ":" + canonical_text(
                value[key], allowed, path + (key,), allowed_geometry))
        return "{" + ",".join(items) + "}"
    if isinstance(value, list):
        return "[" + ",".join(
            canonical_text(item, allowed, path + (index,), allowed_geometry)
            for index, item in enumerate(value)) + "]"
    if isinstance(value, (float, Decimal)):
        raise DecimalLexemeError(
            f"{path}", "material 命名面 fontSize 以外的位置不接受小数字面量")
    if isinstance(value, int) and abs(value) > SAFE_INTEGER:
        raise DecimalLexemeError(f"{path}", "整数超出安全范围")
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def check_fonts(document: dict) -> None:
    """把三种载体的字号先按 1.1.0 约定核一遍，错误用**点号路径**报给作者。

    已发布校验器也能查出同一问题，但它报的是元组路径
    （`('materials', 0, 'body', …)`），对作者不友好；这里先走一遍给出可读路径。
    """
    if not isinstance(document, dict):
        return
    carriers: list[tuple[set, dict]] = []
    if isinstance(document.get("materials"), list):
        carriers.append((font_paths(document["materials"], ("materials",)),
                         document))
    for index, slot in enumerate(document.get("materialImports") or []):
        if isinstance(slot, dict) and isinstance(slot.get("materials"), list):
            carriers.append((font_paths(slot["materials"],
                                        ("materialImports", index, "materials")),
                             document))
    inner = document.get("document")
    if isinstance(inner, dict) and isinstance(inner.get("definitions"), list):
        carriers.append((font_paths(inner["definitions"],
                                    ("document", "definitions")), document))
    for allowed, root in carriers:
        for path in allowed:
            node: Any = root
            for step in path:
                if isinstance(node, dict) and step in node:
                    node = node[step]
                elif isinstance(node, list) and isinstance(step, int) and \
                        step < len(node):
                    node = node[step]
                else:
                    break
            else:
                font_number(node, _join_path(path))


def material_content_digest(package: dict) -> str:
    """按 1.1.0 约定算物料内容摘要（`identity_of` 的算法）。"""
    files = [{key: item[key]
              for key in ("packagePath", "mediaType", "contentDigest")}
             for item in package["files"]]
    files.sort(key=lambda item: item["packagePath"].encode("utf-8"))
    payload = {key: package[key]
               for key in ("materials", "assets", "dependencies")}
    payload["files"] = files
    allowed = font_paths(payload["materials"], ("materials",))
    canonical = canonical_text(payload, allowed).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def snapshot_content_digest(snapshot: dict) -> str:
    """快照摘要：材料/图片/依赖/文件索引同 1.0.0，字号按 1.1.0 写。"""
    files = [{key: item[key]
              for key in ("packagePath", "mediaType", "contentDigest")}
             for item in snapshot["files"]]
    files.sort(key=lambda item: item["packagePath"].encode("utf-8"))
    payload = {key: snapshot[key]
               for key in ("materials", "assets", "dependencies")}
    payload["files"] = files
    allowed = font_paths(payload["materials"], ("materials",))
    canonical = canonical_text(payload, allowed).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()
