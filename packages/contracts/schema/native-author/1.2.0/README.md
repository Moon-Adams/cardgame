# 规则工程 1.2.0 · 元素几何

B 发布供 M030 后续迁移使用。原生应用尚未接入。保留 [1.1.0](../1.1.0/README.md) 的独立物料包、快照身份与字号约定。仅规则工程顶层 formatVersion 升至 1.2.0。旧版文件不原地升版，作者明确另存新路径后采用。

新增允许 document.presentation.elements[i] 的 x、y、width、height 按 JSON 十进制读取，绝对值至多 9007199254740991，转为双精度再取最短十进制必须数值相等。坐标允许负数和零，宽高须为正。zIndex 保持整数。canvas 扩展字段沿旧版保留。原工程文档版本保持不变。

[工程结构](rules-project.schema.json) 与 [文件校验](validate.py) 共同定义约束。示例 [geometry.json](geometry.json) 的 x 为 10.5。运行项目 Python 加 -B validate.py geometry.json。其他版本仍使用各自校验器。