"""本地服务（L0）：compile、create_match、view、accept_invocation、receipts。

内存实现，供编辑器试玩与单局运行联调；传输/持久化在 TASK-10/16 细化。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from rules_v1.compiler import compile_package
from rules_v1.domain import match as match_domain
from rules_v1.model.representations import AuthorPackage, CompiledPackage
from rules_v1.model.identity import ObjectRef
from rules_v1.runtime.match_runtime import InvocationRequest, InputReceipt, MatchRuntime


# R10-03a：建局身份转换统一到 domain 层，服务与调试器共用同一实现
_rebind_match_id = match_domain.rebind_match_id


@dataclass
class MatchService:
    matches: dict[str, MatchRuntime] = field(default_factory=dict)
    compiled: dict[str, CompiledPackage] = field(default_factory=dict)
    _seq: int = 0

    def compile(self, author_package: AuthorPackage, method_catalog: Mapping[str, Any],
                capability_profile: Mapping[str, Any]) -> tuple[CompiledPackage | None, list]:
        return compile_package(author_package, method_catalog, capability_profile)

    def create_match(self, compiled: CompiledPackage, initial_state, *,
                     match_id: str | None = None, flow_start: Mapping[str, Any] | None = None,
                     rng: object | None = None) -> str:
        # Formal play supplies its durable identity and configured runtime inputs.
        if match_id is None:
            self._seq += 1
            match_id = f"{compiled.packageId}-{self._seq}"
            while match_id in self.matches:
                self._seq += 1
                match_id = f"{compiled.packageId}-{self._seq}"
        elif not isinstance(match_id, str) or not match_id.strip() or match_id in self.matches:
            raise ValueError("invalid or duplicate match_id")
        state = _rebind_match_id(initial_state, match_id)
        rt = MatchRuntime(state=state, compiled=compiled, flow_start=flow_start, rng=rng)
        self.matches[match_id] = rt
        self.compiled[match_id] = compiled
        return match_id

    def accept_invocation(self, match_id: str, request: InvocationRequest) -> InputReceipt:
        rt = self.matches.get(match_id)
        if rt is None:
            return InputReceipt(request.requestId, "rejected", 0, "unknown match", "")
        return rt.accept_invocation(request)

    def submit_invocation(self, match_id: str, request: InvocationRequest) -> InputReceipt:
        """接纳后驱动结果（R7-02）：演示与客户端共用此协调入口。"""
        rt = self.matches.get(match_id)
        if rt is None:
            return InputReceipt(request.requestId, "rejected", 0, "unknown match", "")
        return rt.submit_invocation(request)

    def view(self, match_id: str, observer: ObjectRef):
        rt = self.matches.get(match_id)
        if rt is None:
            return None
        return rt.project(observer)

    def receipt(self, match_id: str, request_id: str) -> InputReceipt | None:
        """R8-03：优先返回协调结果（含执行失败），其次返回 I2 接纳记录。"""
        rt = self.matches.get(match_id)
        if rt is None:
            return None
        result = rt.submission_results.get(request_id)
        return result if result is not None else rt.receipts.get(request_id)


__all__ = ["MatchService"]
