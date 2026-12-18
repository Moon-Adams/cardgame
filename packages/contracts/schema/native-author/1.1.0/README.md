# 原生物料包与规则工程 1.1.0

物料作者可以把旧牌面里的 12.5 号字和图片一起转存。旧网页导出的灯塔卡在第二个浏览器进程重开后仍显示 12.5px，PNG 解码成功，再导出的工程与第一次下载逐字节相同。新接口将这个数值带入单独保存的物料包及规则工程。文件校验器和三份完整样例随版本提供。[旧网页操作与源文件](../../../../../reports/codex/workflow/20261207-m029-font-size/legacy/README.md)

## 文件与版本选择

物料包使用 `cardgame-material-package`，规则工程使用 `cardgame-rules-project`，两者顶层的 `formatVersion` 均为 `1.1.0`。规则工程的一份内嵌物料快照沿用所属工程的版本。旧网页源文件为 `cardgame-project/1.0.0`，其中游戏文档版本可独立为 `0.2.9`。作者将旧文件另存到新路径后采用新版本。只用整数字号的工程可继续使用原接口。图片、路径、文件摘要、依赖数组、修订号和稳定 ID 沿用 1.0.0 约定。[1.0.0 文件接口](../1.0.0/README.md) · [物料包结构](material-package.schema.json) · [规则工程结构](rules-project.schema.json)

## 字号和摘要

三种载体都可填写 `{物料定义}.body.appearance.forms[i].faces[j].style.fontSize`。物料定义分别位于物料包的 `materials[k]`、规则快照的 `materialImports[s].materials[k]` 或规则原文的 `document.definitions[k]`。定义是 `kind=material`，外观版本是 `1.0.0`，由定义 ID、`formId` 与 `faceId` 定位。其他位置保留原数字约束。外观自身的字段定义见[牌面样式](../../editor-material-appearance/1.0.0/appearance.schema.json)。

文件按 JSON 十进制字面值读取。字号需大于 0、小于等于 9007199254740991，并与该值转成二进制双精度后最短往返十进制表示在数值上相同。这样可以逐字面值检查二次打开会得到什么。例如 `12.5`、`12.50`、`1.25e1` 的唯一摘要表示都是 `12.5`。`0.10000000000000001` 在旧网页会变成 `0.1`，`1e-400` 会变成零，新版读入时报告原字段。其他位置的分数和 `1.0` 等小数字面量继续按原边界报告。摘要把字号按无指数的十进制形式写出，去掉小数末尾的零和多余小数点。材料、图片声明、依赖清单、文件索引的选取和排序沿用 1.0.0，整数字号产生原摘要。文件 SHA-256 仍按实际字节计算。

## 可单独打开的输入

- [物料包](examples/material.json)只有 `lighthouse_card`，保留 `cost`、`home` 和作者扩展，随包带有 `assets/lighthouse.png`。
- [原位规则工程](examples/rules-inline.json)保留整份旧游戏文档。一个只装图片的快照携带素材声明和 PNG 字节。规则文档里的 `lighthouse-front` 继续引用原声明。
- [引用物料快照的规则工程](examples/rules-snapshot.json)把同一份完整的 `lighthouse_card` 定义交给一个物料快照，游戏文档其余内容保留。两种组织方式都将该定义交给唯一来源。快照导入 ID 和摘要可在[对照值](examples/vectors.json)中逐项查询。
- [1.0.0 整数字号对照](examples/integer-1.0.0.json)明确存有字号 12，可直接交原校验器。对照值还包含同一灯塔 PNG 仅改字号为 12 的旧摘要，以及此前已交付的带图物料包摘要。

## 校验入口及移植位置

在项目根执行 `.venv/Scripts/python.exe packages/contracts/schema/native-author/1.1.0/validate.py packages/contracts/schema/native-author/1.1.0/examples/rules-snapshot.json`。检查其他新版样例只需替换最后一个路径。旧整数对照交给 `1.0.0/validate.py`。`read_json(text)` 保留十进制词法精度，`validate(document)` 检查文件，`identity(package)` 计算物料内容摘要，`main(path)` 从磁盘执行。PNG 的实际解码另见旧网页证据。规则内容由既有游戏文档验证和编译入口处理。

Qt 读写接线归 M029。届时物料包的 `read_material_package`、`save_material_package`、`identity_of` 以及规则工程的 `read_rules_project`、`save_rules_project` 按文件版本调用同一数值约定。作者的字号输入、预览、应用、保存、重开和导出在实际窗口验收。[M029 明细与前置](../../../../../cooperation_doc/llm-handoff/full_schedule/M03-流程与布局.md)
