"""Explicit old-author exports and attachment recovery, separate from opening/saving."""
from pathlib import Path
import base64
import hashlib

from PySide6.QtWidgets import QFileDialog
from . import decimal_numbers, game_export, material_document as md, rules_assembly


def repair_text(text, pick):
    data = decimal_numbers.read_json(text)
    if not isinstance(data, dict) or data.get("format") != md.MATERIAL_PACKAGE_FORMAT:
        raise ValueError("请选择物料包。")
    files = data.get("files")
    assets = data.get("assets")
    if not isinstance(files, list) or not isinstance(assets, list):
        raise ValueError("物料包缺少素材清单或文件列表。")
    by_path = {row.get("packagePath"):row for row in files if isinstance(row, dict)}
    changed = 0
    for declaration in assets:
        path = declaration["packagePath"]
        item = by_path.get(path)
        if item and item.get("dataBase64"):
            continue
        source = pick(declaration["assetId"])
        if not source:
            return None
        raw, media = md.read_image_bytes(str(source))
        if raw is None:
            raise ValueError("请提供可读取的原始图片。")
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        if declaration.get("mediaType") != media or digest != declaration.get("contentDigest"):
            raise ValueError("图片与声明的格式或内容不符，请选择原文件。")
        if item is None:
            item = {"packagePath": path, "mediaType": media, "contentDigest": digest}
            files.append(item)
            by_path[path] = item
        item["dataBase64"] = base64.b64encode(raw).decode("ascii")
        changed += 1
    if not changed:
        raise ValueError("没有缺失的图片。")
    paths = decimal_numbers.font_paths(data.get("materials"), ("materials",))
    result = md.read_material_package(decimal_numbers.canonical_text(data, paths))
    if not result.ok:
        raise ValueError(str(result.diagnostics[0]))
    return result.package


def recover(w):
    source, _ = QFileDialog.getOpenFileName(w, "选择缺图的物料包", "", "物料包 (*.json)")
    if not source:
        return
    def pick(key):
        return QFileDialog.getOpenFileName(w, f"补回 {key} 的原始图片", "", "图片 (*.png *.jpg *.jpeg)")[0]
    try:
        package = repair_text(Path(source).read_text(encoding="utf-8-sig"), pick)
        if package is None:
            return
        target, _ = QFileDialog.getSaveFileName(w, "保存修复后的新副本", "", "物料包 (*.json)")
        if not target:
            return
        if Path(target).exists():
            raise ValueError("请另选一个新的文件名。")
        saved = md.save_material_package(package, Path(target))
        if not saved.ok:
            raise ValueError(str(saved.diagnostics[0]))
        w._set_status(f"已补回原图，可打开新副本 {target}")
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as error:
        w._set_status(f"补图失败。{error}", error=True)


def export_document(w):
    if not w.applied:
        w._set_status("请先打开规则工程。")
        return
    assembly = rules_assembly.assemble_project(w.applied, include_dependencies=True)
    if not assembly.ok:
        w._set_status(f"请先补齐规则和物料。{assembly.diagnostics[0]}", error=True)
        return
    body = dict(w.applied, document=assembly.document)
    if assembly.asset_contents:
        body = game_export._with_assembled_contents(body, assembly.asset_contents)
    text, problems = game_export.container_text(body)
    if text is None:
        w._set_status(str(problems[0]), error=True)
        return
    target, _ = QFileDialog.getSaveFileName(w, "导出供旧网页编辑的配置", "", "工程 (*.json)")
    if not target:
        return
    if any(path and w._same_file(target, path) for path in (w.path, w._legacy_source)):
        w._set_status("请另选路径，保留原工程。", error=True)
        return
    ok, error = md._qsavefile_write(Path(target), text)
    w._set_status("已导出作者配置。如需试玩，请先完整校验。" if ok else error, error=not ok)
