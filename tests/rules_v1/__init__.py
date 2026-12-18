"""rules_v1 新测试根。

TASK-00 固定叶目录测试发现：在项目根执行
`.venv/Scripts/python.exe -B -m unittest discover -s tests/rules_v1 -p test_*.py`
配合 PYTHONPATH=python;tests/rules_v1。后续各 Task 在此建立 domain/query 等叶目录。
"""
