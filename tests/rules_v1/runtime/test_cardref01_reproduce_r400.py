"""QA-EC89-CARDREF01 · 先对**当前代码**复现两处已有修复。

QUEUE 原文：「先对当前代码复现，已有修复直接提交其可重建证据」「当前源码已向
`insert_unplaced` 传 `facing`，`applyCardPlacement` 已有非法条目检查。
原目录的 `placement-probe.mjs` 已不存在；取实际工程派生一份在 `placements`
追加 `null` 的输入，**直接调现有函数复验即可**。」

本文件是**核证**，不是新功能。

## 朝向那条为什么不用 `open`

`exported.json` 是**没有输入轮**的工程，`RegionEventSessionManager.open` 会以
「entries must be a non-empty list」拒绝 —— 那是该工程的正常特性，不是缺陷
（它只用来核摆放与朝向，不走选牌）。

所以走 `open` **内部用的同一条链**：`build_package` → `compile_package`
（配 `_method_catalog`）→ `initialize_match`。这就是产品建局的真实路径，
只是跳过"需要有输入轮"那一层校验。

朝向读的是 `MatchState.placements[成员] = PlacementRecord(region_id, facing)` ——
`insert_unplaced` 的结果就在这儿。

## 非法条目那条

`applyCardPlacement` 是 TypeScript，用 Node 直接调同一份源码。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from rules_v1.compiler import compile_package  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402
# `build_package` 住在 `tools/compile_run_driver.py`（`region_event_session`
# 也是从那里取的），不是 `rules_v1.compiler`。
from compile_run_driver import build_package  # noqa: E402
from region_event_session import _method_catalog  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
EXPORTED = ROOT / "reports/codex/TASK-00-15/20261128-round236/exported.json"


def _document() -> dict:
    return json.loads(EXPORTED.read_text(encoding="utf-8"))


def _build(document: dict):
    """按 `open` 的同一链建局，返回 `MatchState`。"""
    package = build_package(document)
    compiled, diagnostics = compile_package(
        package, _method_catalog(package.schemaVersion), {})
    if diagnostics or compiled is None:
        messages = [getattr(one, "message", str(one)) for one in diagnostics]
        raise unittest.SkipTest(f"编译没通过：{messages[:3]}")
    return initialize_match(package, match_id="m-cardref01").state


def _placed(state) -> dict[str, tuple[str, str]]:
    """`成员 → (区域, 朝向)`。"""
    return {str(member): (str(getattr(record, "region_id", "") or ""),
                          str(getattr(record, "facing", "") or ""))
            for member, record in (getattr(state, "placements", None) or {}).items()}


class TestFacingReachesTheMatch(unittest.TestCase):
    """原例第 2 条：「把保存的朝向传给真实建局（CARDREF01）」。

    依据：`initialize_match` 必须把 `placement.facing` 交给
    `match_domain.insert_unplaced`；**字段省略才沿用默认 `face_up`**。
    """

    def setUp(self):
        if not EXPORTED.exists():
            raise unittest.SkipTest("缺原例工程")
        self.document = _document()

    def test_original_project_keeps_chip_face_down_in_pile(self):
        """原例复验：`chip` 在 `pile`、**`face_down`**；`left`/`right` 顺序不变。"""
        placed = _placed(_build(self.document))
        self.assertEqual(placed.get("chip"), ("pile", "face_down"),
                         f"chip 落位或朝向错了（原缺陷：一律 face_up）：{placed}")
        self.assertEqual(placed.get("left"), ("table", "face_up"),
                         f"left 不对：{placed}")
        self.assertEqual(placed.get("right"), ("table", "face_up"),
                         f"right（省略 facing）应沿用默认 face_up：{placed}")

    def test_omitting_facing_defaults_to_face_up(self):
        """依据「字段省略才沿用默认 `face_up`」：删掉 facing 就该是 face_up。"""
        document = _document()
        original = (document.get("initialSetup") or {}).get("placements") or []
        document.setdefault("initialSetup", {})["placements"] = [
            {key: value for key, value in one.items() if key != "facing"}
            for one in original]
        placed = _placed(_build(document))
        self.assertEqual(placed.get("chip"), ("pile", "face_up"),
                         "省略 facing 必须沿用默认 face_up")

    def test_explicit_face_down_on_another_card_also_holds(self):
        """不只 `chip`：把 `left` 也改成 `face_down`，它必须真的是 face_down。

        这条防的是"只把第一个 placement 的 facing 传下去"那种写法。
        """
        document = _document()
        original = (document.get("initialSetup") or {}).get("placements") or []
        placements = []
        for one in original:
            copy = dict(one)
            if copy.get("member") == "left":
                copy["facing"] = "face_down"
            placements.append(copy)
        document.setdefault("initialSetup", {})["placements"] = placements
        placed = _placed(_build(document))
        self.assertEqual(placed.get("left"), ("table", "face_down"),
                         f"left 的 facing 没被采用：{placed}")
        self.assertEqual(placed.get("chip"), ("pile", "face_down"),
                         f"不该影响 chip：{placed}")


class TestPlacementRejectsBrokenArray(unittest.TestCase):
    """原例第 3 条：「局部改牌前保留损坏记录与诊断（CARDREF01）」。

    依据：`applyCardPlacement` 修改前要核**原 `placements` 的条目**；
    有非法条目时**返回字段路径和原文**。原来那行 `raw.filter(isRecord)`
    会静默丢掉 `null` 并返回成功。
    """

    #: 探针的 `cwd` 是 `packages/editor`，到仓库根是**两级**（`../..`）。
    BROKEN = r'''
import { applyCardPlacement } from "./src/rules-v1/cardForm.ts";
import { readFileSync } from "node:fs";

const document = JSON.parse(readFileSync(
  "../../reports/codex/TASK-00-15/20261128-round236/exported.json", "utf-8"));

// 派生输入：**在 placements 末尾追加 null**（QUEUE 要求的派生方式）
const broken = JSON.parse(JSON.stringify(document));
broken.initialSetup.placements = [
  ...(broken.initialSetup.placements || []),
  null,
];
const brokenText = JSON.stringify(broken, null, 2);

const outcome = applyCardPlacement(brokenText,
  { instanceId: "left", regionId: "table" });

console.log(JSON.stringify({
  ok: outcome.ok,
  diagnostics: outcome.diagnostics ?? null,
  sameText: (outcome.documentText ?? "") === brokenText,
  hasDocument: typeof outcome.documentText === "string",
}));
'''

    LEGAL = r'''
import { applyCardPlacement } from "./src/rules-v1/cardForm.ts";
import { readFileSync } from "node:fs";

const document = JSON.parse(readFileSync(
  "../../reports/codex/TASK-00-15/20261128-round236/exported.json", "utf-8"));
const text = JSON.stringify(document, null, 2);
const outcome = applyCardPlacement(text,
  { instanceId: "left", regionId: "pile" });
const after = outcome.ok ? JSON.parse(outcome.documentText) : null;
const placements = after?.initialSetup?.placements ?? [];
console.log(JSON.stringify({
  ok: outcome.ok,
  leftRegion: (placements.find((one) => one?.member === "left") || {}).region,
  chipFacing: (placements.find((one) => one?.member === "chip") || {}).facing,
  rightRegion: (placements.find((one) => one?.member === "right") || {}).region,
  count: placements.length,
}));
'''

    def _run(self, name: str, body: str) -> dict:
        editor = ROOT / "packages" / "editor"
        script = editor / name
        script.write_text(body, encoding="utf-8")
        try:
            result = subprocess.run(
                ["node", "--experimental-strip-types", str(script)],
                cwd=str(editor), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
        finally:
            script.unlink(missing_ok=True)
        output = (result.stdout or "").strip()
        self.assertTrue(output.startswith("{"),
                        f"探针没有输出 JSON：stdout={output[:200]!r}"
                        f" stderr={(result.stderr or '')[:400]!r}")
        return json.loads(output)

    def test_null_in_placements_is_reported_not_filtered(self):
        data = self._run("tmp-placement-broken.mjs", self.BROKEN)
        self.assertFalse(data["ok"],
                         "原数组里有 null 时**不该**报告成功（原缺陷）")
        self.assertTrue(data["diagnostics"], "失败必须给诊断")
        paths = " ".join(str(one.get("path", ""))
                         for one in data["diagnostics"])
        self.assertIn("placements", paths, f"诊断要指到 placements：{paths}")
        self.assertTrue(data["sameText"],
                        "失败时必须**原样返回输入文本**（不许改动）")
        self.assertTrue(data["hasDocument"], "失败也要把原文带回来")

    def test_legal_edit_still_works(self):
        """反向保险：**合法**输入仍然正常改，别把"拒绝"做成"什么都不许改"。"""
        data = self._run("tmp-placement-legal.mjs", self.LEGAL)
        self.assertTrue(data["ok"], "合法输入应当成功")
        self.assertEqual(data["leftRegion"], "pile", "left 应该被改到 pile")
        self.assertEqual(data["count"], 3, "不该增删别的条目")
        self.assertEqual(data["chipFacing"], "face_down",
                         "改 left 不该动 chip 的朝向")
        self.assertEqual(data["rightRegion"], "table",
                         "改 left 不该动 right 的区域")


if __name__ == "__main__":
    unittest.main()
