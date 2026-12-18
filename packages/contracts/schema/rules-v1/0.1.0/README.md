# rules_v1 机器契约候选目录

本目录 `0.1.0/` 为机器契约首版候选目录，对应 `docs/15` 与任务指南04第 2 节的
`packages/contracts/schema/rules-v1/0.1.0/`。TASK-00 只建立目录骨架与版本入口
占位；S01—S08 的实际 schema 字段、`version.json` 版本入口和共享夹具由 TASK-01/02
发布并冻结。冻结后本目录文件保持原字节，语义变化发布新版本目录。

- 版本：schemaVersion 0.1.0（候选）、semanticVersion 0.1.0（候选）。
- 校验：JSON Schema Draft 2020-12；Python 端用 jsonschema 4.25.0 校验。
- 冻结时机：TASK-02 完成后 B 发布第一版并记录目录文件 SHA-256 与公共夹具。
