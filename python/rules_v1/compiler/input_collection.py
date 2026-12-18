"""Compile explicit collection policies on the flow's existing input-round declaration."""
from .host_fields import FieldError, LIMIT

KIND = "input-collection/1"


def compile_collections(doc):
    regions = {r["id"] for r in doc["definitions"] if r["kind"] == "region"}
    dictionaries = {(p["id"], p["version"]) for p in doc.get("patterns", ())
                    if isinstance(p, dict) and p.get("kind") == "pattern-dictionary/1"}
    found = set()
    for i, flow in enumerate(doc.get("flows", ())):
        for j, item in enumerate(flow.get("inputRounds") or ()):
            if not isinstance(item, dict) or "collection" not in item:
                continue
            path = f"/flows/{i}/inputRounds/{j}/collection"
            spec = item["collection"]
            if (not isinstance(spec, dict) or spec.get("version") != KIND or "cardChoice" in item or
                    item.get("mode") not in ("first", "all", "fixed-count")):
                raise FieldError(path, "请检查多人收集版本与模式")
            if item.get("id") in found:
                raise FieldError(path, "多人输入轮编号需唯一")
            found.add(item.get("id"))
            if "prompt" in spec:
                prompt = spec["prompt"]
                if (not isinstance(prompt, dict) or not prompt or set(prompt) - {"action", "field"}
                        or any(not isinstance(text, str) or not text.strip() or len(text) > 80
                               for text in prompt.values())):
                    raise FieldError(path + "/prompt", "请为玩家填写 1 到 80 字的动作或选项说明")
            kind = spec.get("kind")
            if kind not in ("allocation", "permutation", "pattern", "integer", "piece"):
                raise FieldError(path, "请选择提交内容类型")
            if not isinstance(spec.get("field"), str) or not spec["field"].strip():
                raise FieldError(path, "请填写锁定后使用的字段名")
            if any(type(spec.get(k)) is not bool for k in ("allowReplace", "allowWithdraw")):
                raise FieldError(path, "请指定是否允许修改和撤回")
            if kind != "integer" and spec.get("regionId") not in regions:
                raise FieldError(path, "请选择候选区域")
            for name in ("onEmpty", "onMissing", "onTimeout"):
                if name in spec and spec[name] not in flow.get("states", ()):
                    raise FieldError(path + "/" + name, "请选择本流程的后续状态")
            if item["mode"] == "fixed-count" and (
                    type(spec.get("required")) is not int or
                    not 1 <= spec["required"] <= len(item.get("participantRefs") or [])):
                raise FieldError(path + "/required", "所需份数必须在参与人数范围内")
            if kind == "allocation" and (type(spec.get("total")) is not int or not 0 <= spec["total"] <= LIMIT):
                raise FieldError(path + "/total", "请填写非负分配总量")
            value = spec.get("default")
            if value is not None and (type(value) is not int or abs(value) > LIMIT or kind != "integer"):
                raise FieldError(path + "/default", "仅整数可指定默认值，其他类型请留空")
            if "tableRegionId" in spec and (kind != "pattern" or spec["tableRegionId"] not in regions
                                            or spec["tableRegionId"] == spec.get("regionId")):
                raise FieldError(path + "/tableRegionId", "请选择独立的桌面比较区域")
            if kind == "pattern":
                ref = spec.get("dictionary")
                if not isinstance(ref, dict) or (ref.get("id"), ref.get("version")) not in dictionaries:
                    raise FieldError(path + "/dictionary", "请选择已有的牌型字典及版本")
    return found
