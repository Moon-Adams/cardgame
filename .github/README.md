# Cardgame · 桌游规则编辑器

用桌面编辑器制作卡牌、编排规则并逐轮试玩。可以从双人比大小开始，调整胜利条件，把改好的规则工程另存为 JSON。

## 在 Windows 上体验

在仓库根目录打开 PowerShell，使用 Python 3.13 创建独立环境。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-native-author.txt
$env:PYTHONPATH = "$PWD\python"
.\.venv\Scripts\python.exe -m native_author --demo
~~~

进入示例后点「逐轮试玩」，再到「抽牌与计分」修改获胜条件。将启动参数改为 `--rules` 可打开规则编辑窗口，去掉参数可进入物料窗口。

## 代码导航

- [桌面编辑器](../python/native_author) 使用 PySide6，包含物料、规则编辑和试玩入口。
- [规则内核](../python/rules_v1) 负责校验、编译与运行。
- [作者工具](../python/author_agent) 提供可编程编辑接口。模型接入仍在开发，运行示例无需提供密钥。
- [数据契约](../packages/contracts/schema) 和 [测试](../tests) 记录工程格式与行为示例。

这是开发中的源码快照。仓库保留部分早期网页代码。内部协作资料、验收报告及含灯塔图片的 1.1.0 样例未随仓库发布，依赖这些资料的链接与测试需要本地补充文件。

[MIT License](../LICENSE)
