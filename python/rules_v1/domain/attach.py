"""附着关系（标记附着宿主，无环）。

attachments 为 child -> host 映射；attach/reattach 检查链无环（child 不能是其
后代的宿主链成员），改挂由调用方递增 attachmentRevision。链长度受当前有限实例集限制。
"""
from __future__ import annotations

from typing import Mapping

from rules_v1.domain.errors import BusinessFailure


def attach(attachments: Mapping[str, str], child: str, host: str) -> dict[str, str]:
    """附着 child 到 host，检查无环；返回新映射（不修改传入）。"""
    if child == host:
        raise BusinessFailure("BUSINESS-001", "attachment cycle (self)")
    # 沿 host 的宿主链走；若链上出现 child，则 child→host 会成环。
    current = host
    seen: set[str] = set()
    while True:
        if current == child:
            raise BusinessFailure("BUSINESS-001", "attachment cycle")
        if current in seen:
            raise BusinessFailure("BUSINESS-001", "attachment cycle")
        seen.add(current)
        if current not in attachments:
            break
        current = attachments[current]
    new = dict(attachments)
    new[child] = host
    return new


def reattach(attachments: Mapping[str, str], child: str, new_host: str) -> dict[str, str]:
    """改挂 child 到 new_host；等价于 attach 但显式表达改挂语义。"""
    return attach(attachments, child, new_host)


def attachment_chain(attachments: Mapping[str, str], child: str) -> list[str]:
    """从 child 沿宿主链返回链（child 在前）；无环由 attach 保证。"""
    chain = [child]
    current = child
    seen: set[str] = {child}
    while current in attachments:
        current = attachments[current]
        if current in seen:
            raise BusinessFailure("BUSINESS-001", "attachment cycle")
        seen.add(current)
        chain.append(current)
    return chain


def attachment_closure(attachments: Mapping[str, str], root: str) -> tuple[str, ...]:
    """root 的附着闭包：所有经宿主链间接挂在 root 下的对象（不含 root）。

    按层展开、同层按名称排序，保证结果确定；输入若已含环则明确拒绝。
    """
    children: dict[str, list[str]] = {}
    for child, host in attachments.items():
        if child == host:
            raise BusinessFailure("BUSINESS-001", "attachment cycle (self)")
        children.setdefault(host, []).append(child)
    result: list[str] = []
    seen: set[str] = {root}
    frontier = [root]
    while frontier:
        nxt: list[str] = []
        for node in frontier:
            for child in sorted(children.get(node, ())):
                if child in seen:
                    raise BusinessFailure("BUSINESS-001", "attachment cycle")
                seen.add(child)
                result.append(child)
                nxt.append(child)
        frontier = nxt
    return tuple(result)


def detach_subtree(attachments: Mapping[str, str], root: str) -> tuple[dict[str, str], tuple[str, ...]]:
    """宿主结束时清理：移除 root 及其全部附着闭包，返回剩余映射与被移除对象。

    root 自身的宿主关系也一并移除（宿主已结束）。
    """
    removed = attachment_closure(attachments, root)
    drop = {root, *removed}
    remaining = {child: host for child, host in attachments.items() if child not in drop}
    return remaining, removed


__all__ = ["attach", "reattach", "attachment_chain", "attachment_closure", "detach_subtree"]
