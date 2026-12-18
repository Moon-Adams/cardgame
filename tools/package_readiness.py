"""六包就绪看板（TASK-15）：把缺口矩阵转成“谁被什么挡住、下一步做什么”。

用途：A/F 的输入到位时能直接开工，不必重新盘点。看板由 `capability-gap.json` 生成，
不手工维护，因而不会与缺口矩阵漂移。

用法：
    .venv/Scripts/python.exe -B tools/package_readiness.py --write     # 生成 md + json
    .venv/Scripts/python.exe -B tools/package_readiness.py --check     # 与磁盘内容比对，漂移即退出 1
    .venv/Scripts/python.exe -B tools/package_readiness.py --json      # 只打印模型
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parents[1]
GAP_PATH = ROOT / "reports" / "deepseek" / "TASK-15" / "capability-gap.json"
MD_PATH = ROOT / "reports" / "deepseek" / "TASK-15" / "package-readiness.md"
JSON_PATH = ROOT / "reports" / "deepseek" / "TASK-15" / "package-readiness.json"

BLOCKING_OWNERS = ("A", "F")


@dataclass(frozen=True)
class Item:
    need: str
    status: str
    owner: str
    note: str


@dataclass(frozen=True)
class PackageModel:
    package_id: str
    name: str
    ready: tuple[Item, ...]
    blocked: tuple[Item, ...]
    counts: Mapping[str, int]


def build_model(gap: Mapping[str, object]) -> dict[str, object]:
    packages: list[PackageModel] = []
    decisions: dict[str, list[dict[str, str]]] = {"A": [], "F": []}
    for package in gap.get("packages", []):
        ready: list[Item] = []
        blocked: list[Item] = []
        counts = {"present": 0, "partial": 0, "missing": 0}
        for need in package.get("needs", []):
            # “需要什么”优先用结构化的 input_request（A/F 输入清单），否则退回 note
            item = Item(str(need["need"]), str(need["status"]), str(need["owner"]),
                        str(need.get("input_request") or need.get("note", "")))
            counts[item.status] = counts.get(item.status, 0) + 1
            if item.owner in BLOCKING_OWNERS:
                blocked.append(item)
                decisions[item.owner].append(
                    {"package": str(package["id"]), "need": item.need,
                     "status": item.status, "note": item.note})
            else:
                ready.append(item)
        packages.append(PackageModel(str(package["id"]), str(package["name"]),
                                     tuple(ready), tuple(blocked), counts))
    summary = {
        "packages": len(packages),
        "ready_items": sum(len(p.ready) for p in packages),
        "blocked_items": sum(len(p.blocked) for p in packages),
        "decisions": {owner: len(items) for owner, items in decisions.items()},
    }
    return {"packages": packages, "decisions": decisions, "summary": summary}


def _counts_text(counts: Mapping[str, int]) -> str:
    return f"{counts.get('present', 0)} / {counts.get('partial', 0)} / {counts.get('missing', 0)}"


def render_markdown(model: Mapping[str, object]) -> str:
    """渲染确定性看板（同一输入永远得到同一文本）。"""
    packages: list[PackageModel] = list(model["packages"])  # type: ignore[arg-type]
    decisions: Mapping[str, list[dict[str, str]]] = model["decisions"]  # type: ignore[assignment]
    summary: Mapping[str, object] = model["summary"]  # type: ignore[assignment]
    lines: list[str] = [
        "# 六包就绪看板（TASK-15，由 capability-gap.json 生成）",
        "",
        "> 本文件由 `tools/package_readiness.py --write` 生成，请勿手改；与缺口矩阵不一致时 `--check` 会失败。",
        "",
        "## 总览",
        "",
        f"- 包数：{summary['packages']}",
        f"- 可自由推进的条目（归属 B/D/E）：{summary['ready_items']}",
        f"- 被外部输入挡住的条目（归属 A/F）：{summary['blocked_items']}",
        f"- 待 A 决定：{summary['decisions']['A']}；待 F 论证：{summary['decisions']['F']}",
        "",
        "## 逐包状态",
        "",
        "| 包 | present / partial / missing | 可推进条目 | 被挡住条目 |",
        "| --- | --- | --- | --- |",
    ]
    for package in packages:
        lines.append(f"| {package.package_id} {package.name} | {_counts_text(package.counts)} | "
                     f"{len(package.ready)} | {len(package.blocked)} |")
    lines.extend(["", "## 被外部输入挡住的条目", ""])
    for owner in ("A", "F"):
        items = decisions.get(owner, [])
        lines.append(f"### 待 {owner}（{len(items)} 条）")
        lines.append("")
        if not items:
            lines.extend(["（无）", ""])
            continue
        lines.extend(["| 包 | 需求 | 当前状态 | 需要什么 |", "| --- | --- | --- | --- |"])
        for item in items:
            lines.append(f"| {item['package']} | {item['need']} | {item['status']} | {item['note']} |")
        lines.append("")
    lines.extend(["## 可自由推进的条目", ""])
    for package in packages:
        if not package.ready:
            continue
        lines.append(f"### {package.package_id} {package.name}")
        lines.append("")
        lines.extend(["| 需求 | 状态 | 归属 | 说明 |", "| --- | --- | --- | --- |"])
        for item in package.ready:
            lines.append(f"| {item.need} | {item.status} | {item.owner} | {item.note} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_json(model: Mapping[str, object]) -> str:
    payload = {
        "summary": model["summary"],
        "packages": [
            {"packageId": p.package_id, "name": p.name, "counts": dict(p.counts),
             "ready": [i.__dict__ for i in p.ready],
             "blocked": [i.__dict__ for i in p.blocked]}
            for p in model["packages"]  # type: ignore[union-attr]
        ],
        "decisions": model["decisions"],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_outputs() -> None:
    model = build_model(json.loads(GAP_PATH.read_text("utf-8")))
    MD_PATH.write_text(render_markdown(model), "utf-8")
    JSON_PATH.write_text(render_json(model), "utf-8")


def check_outputs() -> list[str]:
    model = build_model(json.loads(GAP_PATH.read_text("utf-8")))
    problems: list[str] = []
    expected_md = render_markdown(model)
    expected_json = render_json(model)
    if not MD_PATH.is_file() or MD_PATH.read_text("utf-8") != expected_md:
        problems.append("package-readiness.md 与缺口矩阵不一致（请运行 --write）")
    if not JSON_PATH.is_file() or JSON_PATH.read_text("utf-8") != expected_json:
        problems.append("package-readiness.json 与缺口矩阵不一致（请运行 --write）")
    return problems


def main(argv: list[str]) -> int:
    if "--write" in argv:
        write_outputs()
        print("package_readiness: 已生成 package-readiness.md / .json")
        return 0
    if "--check" in argv:
        problems = check_outputs()
        for problem in problems:
            print(f"[FAIL] {problem}")
        print("package_readiness: OK" if not problems else "package_readiness: 漂移")
        return 0 if not problems else 1
    model = build_model(json.loads(GAP_PATH.read_text("utf-8")))
    print(render_json(model), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
