"""Maintain named appearance IDs on one material draft; preserve imported snapshots."""
from copy import deepcopy
from . import material_document as md
from .layout_assets import element_references


def revise_appearance(package, material_id, form_id, face_id, operation, new_id="", *, linked=()):
    result = deepcopy(package)
    material = md.find_material(result, material_id)
    if not material:
        raise ValueError("请选择物料。")
    body = material["body"]
    appearance = body.get("appearance") or {}
    forms = appearance.get("forms") or []
    target = next((f for f in forms if f["formId"] == form_id), None)
    if not forms or (operation != "reset" and not target):
        raise ValueError("请先选择形态。")
    affected = forms if operation == "reset" else [target]
    for form in affected:
        key = form["formId"]
        if operation != "rename":
            rules = body.get("cardForms", {})
            if (not isinstance(rules, dict) or not isinstance(rules.get("transitions", []), list)
                    or any(not isinstance(item, dict) for item in rules.get("transitions", []))):
                raise ValueError("形态转换记录不完整，请先检查形态规则。")
            if key == rules.get("initial") or any(key in (item.get("from"), item.get("to"))
                                                 for item in rules.get("transitions", [])):
                raise ValueError(f"「{key}」用于初始形态或转换，请先修改形态转换。")
        for face in form.get("faces", []):
            side = face["faceId"]
            if operation == "rename" and side != face_id:
                continue
            for project in (result, *linked):
                if project and element_references(project, material_id, key, side):
                    raise ValueError(f"布局仍在使用「{key} / {side}」，请先解除绑定。")
    if operation == "rename":
        faces = target["faces"]
        item = next((f for f in faces if f["faceId"] == face_id), None)
        if item is None:
            raise ValueError("请先选择要改名的牌面。")
        name = new_id.strip()
        if not name or any(f["faceId"] == name for f in faces):
            raise ValueError("请输入一个未使用的新标识。")
        item["faceId"] = name
    elif operation == "remove":
        forms.remove(target)
    elif operation == "reset":
        forms.clear()
    else:
        raise ValueError("无法识别的牌面操作。")
    issues = md.validate_material_package(result)
    if issues:
        raise ValueError("；".join(map(str, issues[:2])))
    return result
