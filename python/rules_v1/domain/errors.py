"""domain 层错误类型与写入集结果。

BusinessFailure 表示业务前提失败（保留段前状态）；ExecutionError 表示执行期
非业务错误。P1 纯方法只抛 BusinessFailure；写入集由方法返回的变化体现。
"""
from __future__ import annotations


class BusinessFailure(Exception):
    """业务前提失败；code 对应 error-codes.json 的稳定 code。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


class ExecutionError(Exception):
    """执行期错误（整段撤销）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


__all__ = ["BusinessFailure", "ExecutionError"]
