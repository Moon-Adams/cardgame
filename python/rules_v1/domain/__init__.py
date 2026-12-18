"""domain 层：主要对象方法（P1 纯计划）。

本包实现 Match / Player / Region / 物料的方法，方法接收当前不可变状态与有类型
参数，返回新状态候选；失败抛 BusinessFailure，调用方保留原状态。段提交与支付/
结果分段属 runtime/executor（TASK-10）。
"""
from __future__ import annotations

from .errors import BusinessFailure, ExecutionError

__all__ = ["BusinessFailure", "ExecutionError"]
