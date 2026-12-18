"""M029 第 2–3 项：命名面的读取与变更（`layout_assets`）。

行文（`m029.md` 第 2–3 条）：
- `resolve_face(project, definition_id, form_id, face_id)` 从既有规则原文/已导入快照
  查**完整稳定身份**，返回对应 face、图片声明与字节，或现有诊断；
- 布局元素用 `presentation.elements[].binding.appearance` 的
  `definitionRef.id`、`formId`、`faceId`；**同一面可供两个元素引用**；
- `change_named_face(package, material_id, form_id, face_id, operation, value)` → `EditResult`：
  - 显示名存 `face.displayName`（**可选文本扩展**），缺省显示 `faceId`
  - 改显示名**保持三个稳定 ID**（definitionId / formId / faceId）
  - 复制时 `value` 是新的 faceId，**整面样式与未知扩展深拷贝、共用图片 ID**，重复 ID 拒绝
  - 删除只检查**本次编辑上下文**中有结构定义的面引用，按旧网页 `removeMaterialFace`
    的定位反馈**列出已用元素**
  - 新候选由**同版本**校验后交回

契约依据：`editor-material-appearance/1.0.0/appearance.schema.json`
（face 的 `additionalProperties` 为 True，故 `displayName` 是合法扩展）。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

OPERATIONS = ("rename", "copy", "remove")


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def _material_definitions(project: Mapping[str, Any]) -> dict[str, dict]:
    """能看到的 material 定义：**物料包顶层**、规则原文、已导入快照，按精确 id 合并。

    规则工程看 `document.definitions` 与 `materialImports[*].materials`；
    单独打开的物料包看它自己的 `materials`。快照/后出现者优先。
    """
    found: dict[str, dict] = {}
    for one in project.get("materials") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            found[one["id"]] = {"kind": "material", "id": one["id"],
                                "body": dict(one.get("body") or {})}
    document = project.get("document") or {}
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and one.get("kind") == "material" and \
                isinstance(one.get("id"), str):
            found[one["id"]] = dict(one)
    for slot in project.get("materialImports") or []:
        if not isinstance(slot, Mapping):
            continue
        for one in slot.get("materials") or []:
            if isinstance(one, Mapping) and isinstance(one.get("id"), str):
                found[one["id"]] = {"kind": "material", "id": one["id"],
                                    "body": dict(one.get("body") or {})}
    return found


def _appearance(definition: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    if not isinstance(definition, Mapping):
        return None
    body = definition.get("body")
    if not isinstance(body, Mapping):
        return None
    appearance = body.get("appearance")
    return appearance if isinstance(appearance, Mapping) else None


def _sources(project: Mapping[str, Any]) -> list[dict]:
    """把工程拆成**按来源分开**的素材/文件集合（C379 `QA-M029-ASSET-OWNER01`）。

    v1 的 `_asset_declarations` / `_file_bytes` 把所有来源拍平成一个字典，
    同路径不同字节时"先到先得"，于是第二槽的面拿到了第一槽的图片字节。
    这里保留来源标签，供 `resolve_face` 按**面的归属槽**解析。
    顺序：物料包顶层 → 规则原文 `document` → 各快照槽。
    """
    sources: list[dict] = []

    def add(label: str, container: Any) -> None:
        if not isinstance(container, Mapping):
            return
        sources.append({
            "label": label,
            "materials": {str(one.get("id")): one
                          for one in (container.get("materials") or [])
                          if isinstance(one, Mapping) and isinstance(one.get("id"), str)},
            "assets": {str(one.get("assetId")): dict(one)
                       for one in (container.get("assets") or [])
                       if isinstance(one, Mapping)
                       and isinstance(one.get("assetId"), str)},
            "files": {str(one.get("packagePath")): dict(one)
                      for one in (container.get("files") or [])
                      if isinstance(one, Mapping)
                      and isinstance(one.get("packagePath"), str)},
        })

    add("", project)
    document = project.get("document")
    add("document", document)
    for index, slot in enumerate(project.get("materialImports") or []):
        add(f"materialImports[{index}]", slot)
    return sources


def _asset_declarations(project: Mapping[str, Any]) -> dict[str, dict]:
    """工程里能看到的素材声明（**物料包顶层** + 文档 + 各快照），按 assetId。

    注意：这是**拍平视图**，同 assetId 出现在多个来源时只保留先到的那个。
    需要按来源判定时用 `_sources`（`resolve_face` 就是这么做的）。
    """
    found: dict[str, dict] = {}
    for source in _sources(project):
        for asset_id, declaration in source["assets"].items():
            found.setdefault(asset_id, declaration)
    return found


def _file_bytes(project: Mapping[str, Any]) -> dict[str, dict]:
    """包内路径 → 文件记录（物料包顶层与各快照都看）。

    同样只是拍平视图；按来源判定请用 `_sources`。
    """
    found: dict[str, dict] = {}
    for source in _sources(project):
        for path, entry in source["files"].items():
            found.setdefault(path, entry)
    return found


def _digest_of(entry: Mapping[str, Any]) -> str | None:
    digest = entry.get("contentDigest")
    return digest if isinstance(digest, str) and digest else None


def _paths_match(left: Any, right: Any) -> bool:
    return isinstance(left, str) and isinstance(right, str) and left == right


def _attach_asset(project: Mapping[str, Any], definition_id: str,
                  result: dict, face_id: str) -> None:
    """把素材声明与**同来源**的图片字节放进 `result`（C379 `QA-M029-ASSET-OWNER01`）。

    判定顺序：
    1. 先找**面所属定义**的来源（哪个来源里有这个材料），并在**该来源**里找 `assetId`
       声明与 `packagePath` 文件记录；
    2. 文件记录必须与声明的**路径、媒体类型、摘要**都一致，跨来源歧义一律报冲突；
    3. 若定义在规则原文（`document`）而声明只在某个纯附件快照里，按**声明身份与摘要**
       精确匹配那一条（细则允许"规则原文里的声明仍要能找到附件快照"）。
    """
    asset_id = result["imageAssetId"]
    sources = _sources(project)
    owner = next((one for one in sources
                  if definition_id in one["materials"]), None)
    if owner is not None:
        declaration = owner["assets"].get(asset_id)
        if declaration is not None:
            entry = _verify_in_source(owner, declaration, asset_id, face_id, result)
            if entry is not None or result["diagnostics"]:
                return
    # 回退：规则原文（或定义所属来源）里那份**同 ID 声明**是筛选锚。
    # C414 `QA-M029-ASSET-OWNER01`：v1 只比"每个候选自己的声明 vs 自己的文件"，
    # 于是同 ID、同路径、同类型但**内容不同**的附件也算候选——精确 bb0… 与异内容
    # 56f… 并存时不报冲突却返回无字节；只留 56f… 时甚至把它的 PNG 当合法结果。
    anchor: Mapping[str, Any] | None = None
    document = project.get("document") or {}
    if isinstance(document, Mapping):
        for one in document.get("assets") or []:
            if isinstance(one, Mapping) and one.get("assetId") == asset_id:
                anchor = one
                break
    if anchor is None and owner is not None:
        anchor = owner["assets"].get(asset_id)
    candidates: list[tuple[dict, dict]] = []
    for source in sources:
        declaration = source["assets"].get(asset_id)
        if declaration is None:
            continue
        entry = source["files"].get(str(declaration.get("packagePath")))
        if entry is None:
            continue
        if not _same_identity(declaration, entry):
            continue
        # 有锚时，候选还要与**锚声明**完全一致（路径、媒体类型、摘要）
        if anchor is not None and not _same_identity(anchor, declaration):
            continue
        candidates.append((source, declaration))
    if not candidates:
        if anchor is not None:
            # 有锚但零个精确匹配 -> 具名拒绝，不返回任何字节
            result["diagnostics"] = [_diag(
                "$.assets",
                f"面 {face_id} 引用的素材 {asset_id} 有声明，但没有任何附件"
                f"与其路径/媒体类型/摘要完全一致"
                f"（声明：{anchor.get('packagePath')!r}、"
                f"{anchor.get('mediaType')!r}、{_digest_of(anchor)!r}）；"
                f"不拼接、不降级采用异内容附件")]
            return
        result["diagnostics"] = [_diag(
            "$.assets", f"面 {face_id} 引用的素材 {asset_id} 没有声明")]
        return
    if len(candidates) > 1:
        result["diagnostics"] = [_diag(
            "$.assets",
            f"素材 {asset_id} 在多个来源里同名同摘要（{'、'.join(one['label'] or '物料包顶层' for one, _ in candidates)}）；"
            f"不能拼接返回")]
        return
    source, declaration = candidates[0]
    _verify_in_source(source, declaration, asset_id, face_id, result)


def _same_identity(declaration: Mapping[str, Any],
                   entry: Mapping[str, Any]) -> bool:
    """声明与文件记录是否指同一份字节（路径、媒体类型、摘要都一致）。"""
    if not _paths_match(declaration.get("packagePath"), entry.get("packagePath")):
        return False
    left_type = declaration.get("mediaType")
    right_type = entry.get("mediaType")
    if isinstance(left_type, str) and isinstance(right_type, str) \
            and left_type != right_type:
        return False
    left_digest = _digest_of(declaration)
    right_digest = _digest_of(entry)
    if left_digest is not None and right_digest is not None:
        return left_digest == right_digest
    return True


def _verify_in_source(source: Mapping[str, Any], declaration: Mapping[str, Any],
                      asset_id: str, face_id: str,
                      result: dict) -> dict | None:
    """在**指定来源**里核对声明的文件记录；成功放好 asset/file，失败给诊断。"""
    result["asset"] = dict(declaration)
    path = declaration.get("packagePath")
    entry = source["files"].get(str(path))
    if entry is None:
        result["asset"] = dict(declaration)
        result["diagnostics"] = [_diag(
            "$.files",
            f"面 {face_id} 的图片 {path} 在素材来源"
            f"（{source['label'] or '物料包顶层'}）里没有字节")]
        return None
    if not _same_identity(declaration, entry):
        result["diagnostics"] = [_diag(
            "$.files",
            f"面 {face_id} 的图片 {path} 在来源"
            f"（{source['label'] or '物料包顶层'}）里与声明的类型或摘要不一致"
            f"（声明 {_digest_of(declaration)}，文件 {_digest_of(entry)}）")]
        return None
    result["file"] = dict(entry)
    return entry


def resolve_face(project: Mapping[str, Any], definition_id: str,
                 form_id: str, face_id: str) -> dict:
    """按**三个稳定 ID** 定位命名面，返回面、图片声明与字节，或诊断。

    返回 `{"ok", "materialId", "formId", "faceId", "displayName",
    "imageAssetId", "asset", "file", "face", "diagnostics"}`。
    同一面被两个布局元素引用时，两次解析得到**同一个**身份。

    C373 `QA-M029-RESOLVE-FACE01`：v1 只回 ID、显示名与图片文件记录，**没有回面本身**，
    于是冻结样例的 `style.fontSize = 12.5` 对调用方完全丢失。现在回完整面（深拷贝，
    调用方改它不会回写原工程）。
    """
    result: dict[str, Any] = {
        "ok": False, "materialId": definition_id, "formId": form_id,
        "faceId": face_id, "displayName": face_id, "imageAssetId": None,
        "asset": None, "file": None, "face": None, "diagnostics": [],
    }
    definition = _material_definitions(project).get(definition_id)
    if definition is None:
        result["diagnostics"] = [_diag(
            "$.definitionId",
            f"没有这个物料定义：{definition_id}（原文与已导入快照里都没找到）")]
        return result
    appearance = _appearance(definition)
    if appearance is None:
        result["diagnostics"] = [_diag(
            "$.definitionId", f"{definition_id} 没有命名面外观（appearance）")]
        return result
    for form in appearance.get("forms") or []:
        if not isinstance(form, Mapping) or form.get("formId") != form_id:
            continue
        for face in form.get("faces") or []:
            if not isinstance(face, Mapping) or face.get("faceId") != face_id:
                continue
            style = face.get("style") if isinstance(face.get("style"), Mapping) else {}
            name = face.get("displayName")
            result["ok"] = True
            # 完整面（含 style 与未知嵌套扩展）；深拷贝，调用方改它不回写原工程
            result["face"] = md._deep_copy(dict(face))
            result["displayName"] = name if isinstance(name, str) and name else face_id
            asset_id = style.get("imageAssetId")
            result["imageAssetId"] = asset_id if isinstance(asset_id, str) else None
            if result["imageAssetId"]:
                _attach_asset(project, definition_id, result, face_id)
            # C414：整体结果要与失败诊断一致——图片没解析出来就不算成功，
            # 也不把半套（只有声明、没有字节）当结果交出去。
            result["ok"] = not result["diagnostics"] and bool(
                result["file"] or not result["imageAssetId"])
            return result
    result["diagnostics"] = [_diag(
        "$.faceId",
        f"{definition_id} / {form_id} 下没有命名面 {face_id}")]
    return result


def read_named_faces(package: Mapping[str, Any],
                     material_id: str) -> list[dict]:
    """列出一个物料定义的面：稳定 ID、显示名、图片。"""
    found: list[dict] = []
    for one in package.get("materials") or []:
        if not isinstance(one, Mapping) or one.get("id") != material_id:
            continue
        appearance = _appearance({"body": dict(one.get("body") or {})})
        if appearance is None:
            return found
        for form in appearance.get("forms") or []:
            if not isinstance(form, Mapping):
                continue
            for face in form.get("faces") or []:
                if not isinstance(face, Mapping):
                    continue
                style = face.get("style") if isinstance(face.get("style"), Mapping) else {}
                name = face.get("displayName")
                found.append({
                    "formId": form.get("formId"),
                    "faceId": face.get("faceId"),
                    "displayName": name if isinstance(name, str) and name else None,
                    "shownAs": name if isinstance(name, str) and name
                    else face.get("faceId"),
                    "imageAssetId": style.get("imageAssetId"),
                })
    return found


def _find_material(package: Mapping[str, Any], material_id: str) -> dict | None:
    for one in package.get("materials") or []:
        if isinstance(one, Mapping) and one.get("id") == material_id:
            return dict(one)
    return None


def _locate(package: Mapping[str, Any], material_id: str, form_id: str,
            face_id: str) -> tuple[dict | None, dict | None, dict | None,
                                   list[md.Diagnostic]]:
    """在**本包**里定位 (物料, 形态, 面)，返回**真实对象**（不是拷贝）。

    返回值用于只读判断；要改请用 `_locate_refs` 拿到的容器与下标。
    """
    material, form, face, faces, index, problems = _locate_refs(
        package, material_id, form_id, face_id)
    return material, form, face, problems


def _locate_refs(package: Mapping[str, Any], material_id: str, form_id: str,
                 face_id: str) -> tuple[dict | None, dict | None, dict | None,
                                        list | None, int | None,
                                        list[md.Diagnostic]]:
    """定位并返回**容器与下标**，供调用方原地修改。

    之前这里返回 `dict(face)` 浅拷贝，于是 `candidate_face["displayName"]=…`
    改的是拷贝、根本没写进候选（实测抓到的真缺陷）。
    """
    material = None
    for one in package.get("materials") or []:
        if isinstance(one, Mapping) and one.get("id") == material_id:
            material = one
            break
    if material is None:
        return None, None, None, None, None, [_diag(
            "$.materials", f"本包里没有物料定义 {material_id}")]
    body = material.get("body")
    appearance = body.get("appearance") if isinstance(body, Mapping) else None
    if not isinstance(appearance, dict):
        return material, None, None, None, None, [_diag(
            "$.materials", f"{material_id} 没有命名面外观")]
    for form in appearance.get("forms") or []:
        if not isinstance(form, dict) or form.get("formId") != form_id:
            continue
        faces = form.get("faces")
        if not isinstance(faces, list):
            return material, form, None, None, None, [_diag(
                "$.forms", f"{material_id} / {form_id} 的 faces 不是数组")]
        for index, face in enumerate(faces):
            if isinstance(face, dict) and face.get("faceId") == face_id:
                return material, form, face, faces, index, []
        return material, form, None, faces, None, [_diag(
            "$.faceId", f"{material_id} / {form_id} 下没有命名面 {face_id}")]
    return material, None, None, None, None, [_diag(
        "$.formId", f"{material_id} 下没有形态 {form_id}")]


def element_references(project: Mapping[str, Any], material_id: str,
                       form_id: str, face_id: str) -> list[str]:
    """布局元素里引用这个面的位置（`presentation.elements[].binding.appearance`）。

    规则工程看 `document.presentation`；只给物料包时看它自己的顶层 `presentation`
    （对应细则「只检查本次编辑上下文」）。**同一面被两个元素引用会返回两条。**

    C373 `QA-M029-REF-NAME01`：每条都要带**元素 id**（旧网页给的是稳定 `element.id`），
    元素没有 id 时回退到数组位置，数组路径始终保留。
    """
    found: list[str] = []
    document = project.get("document") or {}
    for label, container in (("$.document.presentation",
                              document.get("presentation")
                              if isinstance(document, Mapping) else None),
                             ("$.presentation", project.get("presentation"))):
        elements = (container.get("elements")
                    if isinstance(container, Mapping) else None)
        for index, element in enumerate(elements or []):
            if not isinstance(element, Mapping):
                continue
            binding = element.get("binding")
            appearance = (binding.get("appearance")
                          if isinstance(binding, Mapping) else None)
            if not isinstance(appearance, Mapping):
                continue
            reference = appearance.get("definitionRef")
            definition_id = (reference.get("id")
                             if isinstance(reference, Mapping) else None)
            if (definition_id == material_id
                    and appearance.get("formId") == form_id
                    and appearance.get("faceId") == face_id):
                spot = f"{label}.elements[{index}]"
                element_id = element.get("id")
                if isinstance(element_id, str) and element_id:
                    spot = f"{spot}（元素 {element_id}）"
                else:
                    spot = f"{spot}（元素位置 {index}，无 id）"
                found.append(spot)
    return found


def change_named_face(package: Mapping[str, Any], material_id: str,
                      form_id: str, face_id: str, operation: str,
                      value: str | None = None,
                      project: Mapping[str, Any] | None = None,
                      ) -> md.EditResult:
    """改显示名 / 复制面 / 删除面。新候选由**同版本**校验后才返回。

    `project` 给规则工程时用它的 `presentation.elements` 查删除引用；
    只给物料包时按本包上下文查（细则「只检查本次编辑上下文」）。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [_diag(
            "$.operation", f"operation 必须是 {OPERATIONS} 之一")])
    candidate = md._deep_copy(dict(package))
    material, form, face, faces, index, problems = _locate_refs(
        candidate, material_id, form_id, face_id)
    if problems:
        return md.EditResult(None, problems)

    if operation == "rename":
        if not isinstance(value, str):
            return md.EditResult(None, [_diag(
                "$.value", "改显示名时 value 必须是文本")])
        text = value.strip()
        if text == "":
            # 空文本 = 回到缺省显示（faceId）；不写 displayName 键
            face.pop("displayName", None)
        else:
            face["displayName"] = text
        return _finish(candidate, material_id, form_id, face_id)

    if operation == "copy":
        if not isinstance(value, str) or not value.strip():
            return md.EditResult(None, [_diag(
                "$.value", "复制时 value 必须是新的 faceId")])
        new_id = value.strip()
        if any(isinstance(one, Mapping) and one.get("faceId") == new_id
               for one in faces):
            return md.EditResult(None, [_diag(
                "$.value",
                f"形态 {form_id} 下已有命名面 {new_id}；复制要用没占用的 ID")])
        clone = md._deep_copy(face)
        clone["faceId"] = new_id
        # 整面样式与未知扩展已深拷贝；图片 ID 指向同一个素材（共用，不复制字节）
        faces.append(clone)
        return _finish(candidate, material_id, form_id, new_id)

    # remove
    used = element_references(project if project is not None else candidate,
                              material_id, form_id, face_id)
    if used:
        return md.EditResult(None, [_diag(
            "$.faceId",
            f"命名面 {face_id} 仍被布局元素引用（{'、'.join(used)}）；"
            f"先解除这些引用再删")])
    remaining = [one for one in faces
                 if not (isinstance(one, Mapping) and one.get("faceId") == face_id)]
    # C373 `QA-M029-EMPTY-FACE01`：v1 在这里硬拒"最后一面"。但旧网页的定义允许
    # 空的 `faces`，冻结 schema 也没有最小长度，独立构造的 faces=[] 能通过 1.1.0
    # 冻结校验与原生物料读入。所以**不在这里加限制**：候选是否有效由 `_finish`
    # 按同版本校验决定；**仍被引用**的删除上面已经拒了。
    faces[:] = remaining
    return _finish(candidate, material_id, form_id, None)


def _finish(candidate: dict, material_id: str, form_id: str,
            face_id: str | None) -> md.EditResult:
    """同版本校验 → 返回候选；不过就**不返回可采用候选**。"""
    if candidate.get("formatVersion") == md.NEW_FORMAT_VERSION:
        problem = md._new_version_problem(candidate)
        problems = [] if problem is None else [_diag("$", problem)]
    else:
        problems = [one for one in md.validate_material_package(candidate)]
    if problems:
        return md.EditResult(None, problems[:8])
    return md.EditResult(candidate, [],
                         {"materialId": material_id, "formId": form_id,
                          "faceId": face_id})
