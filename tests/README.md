# 按模块找测试

| 验证对象 | 测试位置 |
| --- | --- |
| 原生编辑器 | [窗口、材料、保存与试玩](native_author/) |
| 规则内核 | [规则、编译、运行与恢复](rules_v1/) |
| 页面与作者模型 | [页面测试](../packages/editor/tests/) · [模型测试](../packages/project-model/tests/) |
| 协作和工具 | 本层 `test_*.py` · [团队检查](agent/) · [工具测试](tools/) |
| 共用数据 | [固定样例](fixtures/) · [历史样例与探针的引用](../reports/repository-cleanup/20261216/README.md) |

按[运行指南](../quickstart.md)选择环境和范围。从根目录执行 `& ./.venv/Scripts/python.exe -B -m unittest tests.test_function_catalog` 可单独检查函数索引。

长期回归用例放入对应模块的测试目录，复用数据保留稳定路径。只用于某轮复现的脚本随[当轮报告](../reports/README.md)保存，写明命令、输入、预期、实测和替代轮次。旧版测试随[旧运行根](../archive/legacy-runtime/)保留。目录里的文件数、加载到的用例数和实际通过数分别统计。
