"""素材库：查看素材、补交字节、删除素材（M007）。

对照网页端 `packages/editor/src/rules-v1/projectAssets.ts` 的
`fillProjectAssetContents` / `removeProjectAsset` 与
`materialAppearanceForm.ts` 的 `collectMaterialAssetReferences`：

- **补交**只接受**合法字节**，且要与声明**一致**
  （`mediaType` 必须与声明相同；`contentDigest` 必须与新字节实算相同）；
- **删除**前先找**包内使用位置**（物料 / 形态 / 面），
  有引用就拒并**指位**；无引用才删（同时清掉 `files` 里的对应字节）；
- 任何失败都返回 `EditResult(package=None)`，**不改传入的包**。

本模块只做模型层：不写盘、不弹窗；窗口与菜单由 `asset_library_dialog.py`
与 `material_window.py` 负责。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from . import material_document as md

# 素材页允许的媒体类型（与网页端一致：PNG / JPEG）
SUPPORTED_MEDIA_TYPES = ("image/png", "image/jpeg")
OPERATIONS = ("fill", "remove")


@dataclass
class AssetUsage:
    """**一个**使用位置：哪件物料、哪个形态、哪个面、哪个样式键。"""

    materialId: str
    formId: str | None = None
    faceId: str | None = None
    styleKey: str | None = None

    def describe(self) -> str:
        if self.formId is None:
            return f"物料 {self.materialId}"
        if self.faceId is None:
            return f"物料 {self.materialId} / 形态 {self.formId}"
        return (f"物料 {self.materialId} / 形态 {self.formId} / 面 {self.faceId}"
                f"（{self.styleKey}）")


@dataclass
class AssetInfo:
    """一个素材的只读视图。"""

    assetId: str
    packagePath: str | None
    mediaType: str | None
    contentDigest: str | None
    bytes: int
    decodable: bool
    usage: list[AssetUsage]

    @property
    def inUse(self) -> bool:
        return bool(self.usage)


def _asset_record(package: Mapping[str, Any], asset_id: str) -> dict | None:
    for one in package.get("assets") or []:
        if isinstance(one, Mapping) and one.get("assetId") == asset_id:
            return dict(one)
    return None


def usage_of(package: Mapping[str, Any], asset_id: str) -> list[AssetUsage]:
    """找出某个素材在包内的**全部**使用位置。

    面的样式用 `imageAssetId` 指向素材；形态/面的键名是契约里的
    `formId`/`faceId`（不是 `id`）。

    C368 `QA-M007-ATTR01`：v2 另扫 `body.cardAttributes` 里各声明对象上的
    `imageAssetId` 键，把**扩展属性**当成图片引用，于是带该扩展键的整数属性
    会挡住同名素材的合法删除。1.0.0 文件校验器与 Web
    `collectMaterialAssetReferences` 都只认命名面的 `style.imageAssetId`；
    按 B 的决定删除这条推断，`cardAttributes` 作为扩展字典**原样保留**。
    """
    found: list[AssetUsage] = []
    for material in package.get("materials") or []:
        if not isinstance(material, Mapping):
            continue
        material_id = str(material.get("id"))
        body = material.get("body")
        if not isinstance(body, Mapping):
            continue
        appearance = body.get("appearance")
        if not isinstance(appearance, Mapping):
            continue
        forms = appearance.get("forms")
        if not isinstance(forms, (list, tuple)):
            continue
        for form in forms:
            if not isinstance(form, Mapping):
                continue
            form_id = form.get("formId")
            faces = form.get("faces")
            if not isinstance(faces, (list, tuple)):
                continue
            for face in faces:
                if not isinstance(face, Mapping):
                    continue
                style = face.get("style")
                if not isinstance(style, Mapping):
                    continue
                # C367 `QA-M007-REFERENCE01`：v1 枚举**全部** style.items() 并按值相等
                # 认定引用，于是卡面文字（`style.text`）或形状值恰好与素材 ID 同名时
                # 误报在用、合法删除被拒。Web `collectMaterialAssetReferences` 只认
                # `style.imageAssetId` 这一个正式字段，不递归猜其他键；这里对齐。
                reference = style.get("imageAssetId")
                if not isinstance(reference, str) or not reference:
                    continue
                if reference != asset_id:
                    continue
                found.append(AssetUsage(
                    material_id,
                    str(form_id) if form_id is not None else None,
                    str(face.get("faceId")) if face.get("faceId") is not None
                    else None,
                    "imageAssetId"))
    return found


def inspect_asset(package: Mapping[str, Any], asset_id: str) -> AssetInfo | None:
    """返回一个素材的路径 / 摘要 / 字节数 / 可否解码 / 使用位置。"""
    record = _asset_record(package, asset_id)
    if record is None:
        return None
    raw = md.image_bytes_of(package, asset_id)
    decodable = False
    if raw is not None:
        ok, _detail = md.qt_decode(raw, str(record.get("mediaType") or "image/png"))
        decodable = bool(ok)
    return AssetInfo(
        assetId=asset_id,
        packagePath=record.get("packagePath"),
        mediaType=record.get("mediaType"),
        contentDigest=record.get("contentDigest"),
        bytes=len(raw) if raw is not None else 0,
        decodable=decodable,
        usage=usage_of(package, asset_id),
    )


def list_assets(package: Mapping[str, Any]) -> list[AssetInfo]:
    """素材页的列表（按 assetId 排序）。"""
    infos = []
    for one in package.get("assets") or []:
        if not isinstance(one, Mapping):
            continue
        info = inspect_asset(package, str(one.get("assetId")))
        if info is not None:
            infos.append(info)
    return sorted(infos, key=lambda info: info.assetId)


def _digest_of(raw: bytes) -> str:
    import hashlib
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def change_asset(package: Mapping[str, Any], asset_id: str, operation: str,
                 file_path: str | None = None) -> md.EditResult:
    """补交/删除一个素材。失败一律返回 `package=None`，**不改传入的包**。

    - `fill`：用 `file_path` 的字节**替换**该素材内容，要求
      `mediaType` 与声明一致、实算摘要与声明一致（只接受合法字节）；
    - `remove`：只有**没有使用位置**时才允许删除，同时清掉 `files` 里的字节。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的素材操作：{operation!r}（可用 {OPERATIONS}）")])
    record = _asset_record(package, asset_id)
    if record is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.assets.assetId", f"工程里没有这个素材：{asset_id!r}")])

    if operation == "fill":
        return _fill_asset(package, asset_id, record, file_path)
    return _remove_asset(package, asset_id, record)


def _fill_asset(package: Mapping[str, Any], asset_id: str, record: dict,
                file_path: str | None) -> md.EditResult:
    if not file_path:
        return md.EditResult(None, [md.Diagnostic(
            "$file", "补交素材需要一个文件路径")])
    got = md.read_image_bytes(file_path)
    raw, media_type = got[0], got[1] if len(got) > 1 else None
    if raw is None:
        return md.EditResult(None, list(got[1]) if isinstance(got[1], list)
                             else [md.Diagnostic("$file", "读不到图片字节")])
    declared_media = record.get("mediaType")
    if media_type is not None and declared_media is not None \
            and media_type != declared_media:
        return md.EditResult(None, [md.Diagnostic(
            "$.assets.mediaType",
            f"选择的文件类型是 {media_type}，声明是 {declared_media}；"
            f"请选择对应类型的图片")])
    decoded, detail = md.qt_decode(raw, str(declared_media or media_type or "image/png"))
    if not decoded:
        return md.EditResult(None, [md.Diagnostic(
            "$file", f"图片无法解码：{detail}")])
    actual_digest = _digest_of(raw)
    declared_digest = record.get("contentDigest")
    if declared_digest is not None and actual_digest != declared_digest:
        return md.EditResult(None, [md.Diagnostic(
            "$.assets.contentDigest",
            f"字节摘要与声明不符（声明 {declared_digest}，实算 {actual_digest}）")])
    candidate = md._deep_copy(dict(package))
    import base64
    payload = base64.b64encode(raw).decode("ascii")
    target_path = record.get("packagePath")
    replaced = False
    for one in candidate.get("files") or []:
        if isinstance(one, dict) and one.get("packagePath") == target_path:
            one["dataBase64"] = payload
            replaced = True
            break
    if not replaced:
        return md.EditResult(None, [md.Diagnostic(
            "$.files.packagePath",
            f"素材 {asset_id} 声明的路径 {target_path!r} 在 files 里找不到")])
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, list(problems))
    return md.EditResult(candidate, [])


def _remove_asset(package: Mapping[str, Any], asset_id: str,
                  record: dict) -> md.EditResult:
    usage = usage_of(package, asset_id)
    if usage:
        return md.EditResult(None, [md.Diagnostic(
            "$.assets.assetId",
            f"素材 {asset_id} 正被使用，不能删除："
            + "、".join(one.describe() for one in usage[:5]))])
    candidate = md._deep_copy(dict(package))
    target_path = record.get("packagePath")
    candidate["assets"] = [
        one for one in (candidate.get("assets") or [])
        if not (isinstance(one, Mapping) and one.get("assetId") == asset_id)]
    # C367 `QA-M007-SHARED01`：v1 无条件删掉该路径的 `files` 项，但另一个素材
    # （如 `art` 与 `unused_alias` 共用 `assets/art.png`）仍在声明它，候选包随即
    # 判 `asset/file mismatch`、合法删除被拒。只有**剩余声明都不再用该路径**时才清字节
    # （对齐 Web `removeProjectAsset`：先检查剩余声明）。
    still_declared = any(
        isinstance(one, Mapping) and one.get("packagePath") == target_path
        for one in candidate["assets"])
    if not still_declared:
        candidate["files"] = [
            one for one in (candidate.get("files") or [])
            if not (isinstance(one, Mapping) and one.get("packagePath") == target_path)]
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, list(problems))
    return md.EditResult(candidate, [])
