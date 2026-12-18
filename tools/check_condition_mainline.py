"""条件闭环主例：全假 / 唯一真 / 双真 三种停止原因可分辨。

REVIEW round32 第 61 行要求「主例仍须覆盖全假与双真检查，不能把互斥示例自身
当成全部边界覆盖」。本脚本把这三例做成**可重复的固定检查**，而不是一次性实测。

用法：
    python -B tools/check_condition_mainline.py

退出码 0 表示三例都符合预期；非 0 时打印差异。

**这是本地检查，不是验收**：它验证配置→编译→运行→停止原因的链路，
不验证浏览器点击，也不替代 C 的独立验收。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from typing import Any

# 宿主可能是 GBK 控制台：显式切 UTF-8，否则中文说明会抛 UnicodeDecodeError。
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PORT = 5188
NODES = [
    {"id": "counter", "kind": "read", "type": {"type": "integer"},
     "readFrom": "game", "readField": "pc"},
    {"id": "threshold", "kind": "constant", "type": {"type": "integer"},
     "literal": {"type": "integer", "value": 3}},
    {"id": "cmp", "kind": "tool", "type": {"type": "bool"}, "tool": "ge",
     "args": [{"param": "a", "from": "counter"}, {"param": "b", "from": "threshold"}]},
]

ONE_EXIT = [{"id": "e1", "flow": "main", "state": "s1",
             "condition": "cmp", "target": "s2"}]
TWO_EXITS = ONE_EXIT + [{"id": "e2", "flow": "main", "state": "s1",
                         "condition": "cmp", "target": "s3"}]


def package(exits: list[dict[str, Any]]) -> dict[str, Any]:
    """与页面 demoPackage 同构的作者包，只改出口集合。"""
    return {
        "schemaVersion": "0.2.0", "semanticVersion": "0.2.0",
        "packageId": "mainline", "revision": 1,
        "definitions": [{"kind": "real_state", "id": "game", "fields": ["pc"]}],
        "flows": [{"id": "main", "states": ["s1", "s2", "s3"]}],
        "queries": [{"id": "q1", "expression": {
            "basis": "committed_state", "nodes": NODES, "exits": exits}}],
    }


CASES = [
    {
        "name": "all_false",
        "why": "条件不成立：应停留，原因 held",
        "package": package(ONE_EXIT),
        "values": {"pc": 1},
        "expect": {"after": "s1", "changed": False, "reason_prefix": "settled"},
    },
    {
        "name": "single_true",
        "why": "唯一真：应前进到 s2（s2 无出口，最后一步 held）",
        "package": package(ONE_EXIT),
        "values": {"pc": 5},
        "expect": {"after": "s2", "changed": True, "reason_prefix": "settled"},
    },
    {
        "name": "double_true",
        "why": "双真：应暂停且不前进，原因 conflicting",
        "package": package(TWO_EXITS),
        "values": {"pc": 5},
        "expect": {"after": "s1", "changed": False,
                   "reason_prefix": "conflict"},
    },
]


def post(package_payload: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps({"package": package_payload,
                       "values": {"game": values},
                       "flowId": "main"}).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api/compile", data=body,
        headers={"content-type": "application/json"})
    # 本机回环不走代理，否则在带代理的环境里会 502
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=40) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    server = subprocess.Popen(
        ["node", "--experimental-strip-types", "tools/serve_editor.mjs", str(PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    failures: list[str] = []
    try:
        time.sleep(4)
        for case in CASES:
            payload = post(case["package"], case["values"])
            if not payload.get("ok"):
                failures.append(
                    f"{case['name']}: request failed at {payload.get('stage')}: "
                    f"{payload.get('error')}")
                continue
            run = payload.get("run") or {}
            reason = str(run.get("stopReason") or "")
            actual = {"after": run.get("after"), "changed": bool(run.get("changed")),
                      "reason": reason}
            expect = case["expect"]
            problems = []
            if actual["after"] != expect["after"]:
                problems.append(f"after {actual['after']!r} != {expect['after']!r}")
            if actual["changed"] != expect["changed"]:
                problems.append(f"changed {actual['changed']} != {expect['changed']}")
            if not reason.startswith(expect["reason_prefix"]):
                problems.append(
                    f"reason {reason!r} does not start with {expect['reason_prefix']!r}")
            status = "PASS" if not problems else "FAIL"
            print(f"[{status}] {case['name']}: {case['why']}")
            print(f"        after={actual['after']!r} changed={actual['changed']} "
                  f"reason={reason!r}")
            for item in problems:
                print(f"        {item}")
                failures.append(f"{case['name']}: {item}")
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()

    if failures:
        print(f"\nmainline check: {len(failures)} problem(s)")
        return 1
    print("\nmainline check: all 3 cases pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
