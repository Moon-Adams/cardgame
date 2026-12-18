"""**R273 / C 249 工单第 2 条**：共用的「单牌重置样例」夹具。

来源是 C 给的正式样例
`reports/codex/TASK-00-15/20261129-round249/card-reset-example.json` 的**结构**
（不复制文件，而是按同一形状构造，便于按版本与字段参数化）：

- 定义 `playingCard` 的字段 `writes: {"H.WRITE": ["reset"]}`、`resets: {<调用id>: <值>}`
- 一个 invocation：`methodBinding.methodId == "H.WRITE"`、
  `receiverBinding.kind == "material"`、`instanceId == "left"`、
  `parameters: {fieldPath: <字段>, operation: "reset"}`
- 一个事件，其 `resultInvocationIds` **实际列出**该 invocation id

这样 `resets` 才**真的绑定本字段的重置**，能让 `_card_reset_matches` 通过。
"""

from __future__ import annotations

RESET_CALL = "restoreUses"


def card_reset_package(*, version: str, attrs: dict, definition_id: str,
                       field_name: str, call_id: str = RESET_CALL,
                       events: tuple | None = None,
                       invocations: tuple | None = None) -> dict:
    """按正式形状造一个作者包（dict 形式，交给 build_package 用）。"""
    return {
        "schemaVersion": version,
        "semanticVersion": version,
        "packageId": "card-reset-example",
        "revision": 1,
        "definitions": [
            {"kind": "material", "id": definition_id,
             "body": {"cardAttributes": attrs}},
            {"kind": "region", "id": "table"},
        ],
        "flows": [{"id": "main", "states": ["tie"]}],
        "initialSetup": {
            "cards": [{"id": "left", "definitionId": definition_id}],
            "placements": [{"member": "left", "region": "table"}],
        },
        "events": (events if events is not None else ({
            "id": "recycle", "flowId": "main",
            "binding": {"state": "tie"}, "priority": 1,
            "segments": {"paymentInvocationIds": [],
                         "resultInvocationIds": [call_id]},
            "control": {"transition": "tie"},
        },)),
        "invocations": (invocations if invocations is not None else ({
            "id": call_id,
            "methodBinding": {"methodId": "H.WRITE"},
            "receiverBinding": {"kind": "material", "instanceId": "left"},
            "parameters": {"fieldPath": field_name, "operation": "reset"},
            "flowId": "main", "eventId": "recycle",
        },)),
    }


def reset_attrs(field_decl: dict, call_id: str = RESET_CALL) -> dict:
    """给字段声明补上 `writes` / `resets`（**不改动调用方给的类型与默认值**）。"""
    decl = dict(field_decl)
    decl.setdefault("writes", {})["H.WRITE"] = ["reset"]
    decl.setdefault("resets", {})[call_id] = decl.get("default")
    return decl
