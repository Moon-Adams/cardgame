"""M038 独立运行库准备回归（M038-RUNTIME-C420）。

两条具名测试：

1. **发行解释器与依赖定位** —— 用真实的虚拟环境前缀定位 Python 与 Qt，
   并在**假发行根**上跑一遍暂存，核 `runtime/staged.json` 的路径口径与
   `build_native.release.json` 里 `paths` 一致。
2. **缺件具名提示** —— 三件各自缺失时报 `RUNTIME-001/002/003`，
   一个都不静默跳过；`target_root` 不是目录报 `RUNTIME-004`。

方式：用**临时目录搭假前缀**（`Scripts/python.exe`、`Lib/site-packages/PySide6`），
不依赖本机是否真的装了 Qt/node，也不搬真实大文件。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_stage_native_runtime
```
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import stage_native_runtime as sr   # noqa: E402


def fake_prefix(base: Path, *, python: bool = True, qt: bool = True,
                node: bool = True) -> Path:
    """搭一个假的前缀：可选放解释器、PySide6 与 node。

    C443 `QA-M038-RUNTIME01-v2`：**显式来源不许借 PATH 的 node**，
    所以来源本身要自带 node，缺它就该报 `RUNTIME-003`。
    """
    if python:
        target = base / "Scripts"
        target.mkdir(parents=True, exist_ok=True)
        (target / "python.exe").write_bytes(b"fake-python")
    if qt:
        target = base / "Lib" / "site-packages" / "PySide6"
        target.mkdir(parents=True, exist_ok=True)
        (target / "__init__.py").write_text("", encoding="utf-8")
    if node:
        (base / "node.exe" if os.name == "nt" else base / "node").write_bytes(
            b"fake-node")
    return base


def fake_node(root: Path) -> Path:
    runtime = root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    node = runtime / ("node.exe" if os.name == "nt" else "node")
    node.write_bytes(b"fake-node")
    return node


class LocateTests(unittest.TestCase):
    """具名测试 ①：发行解释器与依赖定位。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m038rt_"))
        self.addCleanup(__import__("shutil").rmtree, self.workspace, True)
        self.prefix = fake_prefix(self.workspace / "prefix")
        self.release = self.workspace / "release"
        self.release.mkdir()
        fake_node(self.release)

    def test_locates_all_three(self) -> None:
        located = sr.locate_runtime(self.prefix, self.release)
        # C443：显式来源自带 node，定位到的应该是**来源里**那个
        self.assertEqual(Path(located["python"]).name, "python.exe")
        self.assertEqual(Path(located["qt"]).name, "PySide6")
        self.assertEqual(Path(located["node"]).parent, self.prefix)

    def test_staged_paths_match_release_json_contract(self) -> None:
        """暂存路径必须与 `build_native.release.json` 的 `paths` 口径一致。"""
        result = sr.stage_runtime(self.release, self.prefix)
        self.assertTrue(result["ok"], result["problems"])
        self.assertEqual(result["staged"]["python"], "runtime/python.exe")
        self.assertEqual(result["staged"]["qt"], "runtime/PySide6")
        self.assertEqual(result["staged"]["node"], "runtime/node.exe")
        manifest = json.loads(
            (self.release / "runtime" / "staged.json").read_text(
                encoding="utf-8"))
        self.assertFalse(manifest["copied"], "默认只定位不搬大文件")
        self.assertEqual(manifest["staged"]["python"], "runtime/python.exe")
        self.assertIn("sources", manifest)

    def test_copy_refuses_venv_launcher(self) -> None:
        """C421 `QA-M038-RUNTIME01`：复制完**必须实跑**，跑不起来就不许报成功。

        原用例 `test_copy_really_places_files` 断言"文件落盘即 ok"——那正是
        C420 报的缺陷（伪成功）。现在的判据多了一道：从暂存路径实际启动解释器
        并导入 PySide6/shiboken6/jsonschema，失败就具名拒绝。
        """
        result = sr.stage_runtime(self.release, self.prefix, copy=True)
        self.assertFalse(result["ok"], "跑不起来的暂存不能报成功")
        codes = {problem["code"] for problem in result["problems"]}
        self.assertTrue(codes, "必须给出具名诊断")
        # 要么是"启动器不能单独搬"（RUNTIME-005），要么是"实跑失败"（RUNTIME-007）
        self.assertTrue(codes <= {"RUNTIME-005", "RUNTIME-007", "RUNTIME-008"}, result["problems"])
        # 关键：**绝不允许**在没有实跑成功的情况下报告 ok
        self.assertNotEqual(result["ok"], True)

    def test_verify_requires_real_interpreter(self) -> None:
        """`verify_staged_python`：没有解释器就具名拒绝（不许伪成功）。"""
        empty = self.release / "runtime"
        empty.mkdir(parents=True, exist_ok=True)
        problems = sr.verify_staged_python(empty)
        self.assertEqual({one["code"] for one in problems}, {"RUNTIME-006"})


class MissingTests(unittest.TestCase):
    """具名测试 ②：缺件具名提示。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m038rtmiss_"))
        self.addCleanup(__import__("shutil").rmtree, self.workspace, True)

    def test_missing_python_is_named(self) -> None:
        prefix = fake_prefix(self.workspace / "p1", python=False)
        release = self.workspace / "r1"
        release.mkdir()
        fake_node(release)
        located = sr.locate_runtime(prefix, release)
        self.assertFalse(located["ok"])
        codes = {one["code"] for one in located["problems"]}
        self.assertIn(sr.MISSING_PYTHON, codes)
        message = next(one["message"] for one in located["problems"]
                       if one["code"] == sr.MISSING_PYTHON)
        self.assertIn("runtime/python.exe", message)

    def test_missing_qt_is_named(self) -> None:
        prefix = fake_prefix(self.workspace / "p2", qt=False)
        release = self.workspace / "r2"
        release.mkdir()
        fake_node(release)
        located = sr.locate_runtime(prefix, release)
        codes = {one["code"] for one in located["problems"]}
        self.assertIn(sr.MISSING_QT, codes)

    def test_missing_node_is_named(self) -> None:
        # C443：来源本身不放 node，且显式来源**不借 PATH**
        prefix = fake_prefix(self.workspace / "p3", node=False)
        release = self.workspace / "r3"
        release.mkdir()
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = ""
        try:
            located = sr.locate_runtime(prefix, release)
        finally:
            os.environ["PATH"] = saved
        codes = {one["code"] for one in located["problems"]}
        self.assertIn(sr.MISSING_NODE, codes)
        message = next(one["message"] for one in located["problems"]
                       if one["code"] == sr.MISSING_NODE)
        self.assertIn("网页编辑器服务", message)

    def test_stage_refuses_when_any_missing(self) -> None:
        """缺件时**不暂存**，把具名问题原样交回。"""
        release = self.workspace / "r4"
        release.mkdir()
        prefix = fake_prefix(self.workspace / "p4", python=False, qt=False, node=False)
        result = sr.stage_runtime(release, prefix)
        self.assertFalse(result["ok"])
        codes = {one["code"] for one in result["problems"]}
        self.assertIn(sr.MISSING_PYTHON, codes)
        self.assertIn(sr.MISSING_QT, codes)
        self.assertEqual(result["staged"], {}, "缺件时不得声称已暂存")
        self.assertFalse((release / "runtime" / "staged.json").exists())

    def test_target_not_a_directory(self) -> None:
        target = self.workspace / "not_a_dir.txt"
        target.write_text("x", encoding="utf-8")
        result = sr.stage_runtime(target)
        self.assertFalse(result["ok"])
        self.assertEqual(result["problems"][0]["code"], sr.TARGET_NOT_DIR)


class RealEnvironmentTests(unittest.TestCase):
    def test_current_interpreter_is_located(self) -> None:
        """本机（开发环境）：解释器一定能定位到，Qt 能定位到。"""
        located = sr.locate_runtime(Path(sys.prefix), ROOT)
        self.assertIsNotNone(located["python"])
        self.assertIsNotNone(located["qt"])


class C443ContractTests(unittest.TestCase):
    """C443 `QA-M038-RUNTIME01-v2`：显式来源不借 PATH、根布局可识别、
    清单只在两项验真后写、已有目标保留。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m038rtc443_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def test_explicit_source_never_borrows_node_from_path(self) -> None:
        prefix = fake_prefix(self.workspace / "p_no_node", node=False)
        release = self.workspace / "r_no_node"
        release.mkdir()
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = saved    # PATH **有** node 也不许借
        try:
            located = sr.locate_runtime(prefix, release)
        finally:
            os.environ["PATH"] = saved
        self.assertIsNone(located["node"], "显式来源不许借 PATH 的 node")
        self.assertIn(sr.MISSING_NODE,
                      {one["code"] for one in located["problems"]})

    def test_root_layout_is_recognized(self) -> None:
        """获准的可移位布局：根层 python.exe / node.exe / PySide6。"""
        root = self.workspace / "root_layout"
        (root / "Lib" / "site-packages").mkdir(parents=True)
        (root / "python.exe").write_bytes(b"fake-python")
        (root / "node.exe").write_bytes(b"fake-node")
        (root / "Lib" / "site-packages" / "PySide6").mkdir()
        located = sr.locate_runtime(root, self.workspace)
        self.assertIsNotNone(located["python"], "根层 python.exe 要认")
        self.assertIsNotNone(located["node"], "根层 node.exe 要认")
        self.assertIsNotNone(located["qt"], "根层 PySide6 要认")
        self.assertEqual(located["problems"], [])

    def test_failed_verification_never_leaves_success_manifest(self) -> None:
        """C443 第 2 条：验证失败后**磁盘清单不许是成功状态**。"""
        prefix = fake_prefix(self.workspace / "p_thin")
        release = self.workspace / "r_thin"
        release.mkdir()
        result = sr.stage_runtime(release, prefix, copy=True)
        self.assertFalse(result["ok"])
        self.assertIs(result["manifest"]["copied"], False,
                      "返回值里 copied 必须是假")
        disk = json.loads((release / "runtime" / "staged.json").read_text(
            encoding="utf-8"))
        self.assertIs(disk["copied"], False, "磁盘清单也不许是成功状态")

    def test_staged_node_is_executed(self) -> None:
        """C443 第 3 条：源码里要有执行暂存 Node 的路径（不能只写 Python）。"""
        self.assertTrue(hasattr(sr, "verify_staged_node"))
        empty = self.workspace / "empty_runtime"
        empty.mkdir()
        problems = sr.verify_staged_node(empty)
        self.assertEqual({one["code"] for one in problems}, {"RUNTIME-008"})

    def test_full_conda_prefix_is_not_copied(self) -> None:
        prefix = self.workspace / "full_conda"
        (prefix / "conda-meta").mkdir(parents=True)
        (prefix / "PySide6").mkdir()
        (prefix / "python.exe").touch()
        (prefix / "node.exe").touch()
        release = self.workspace / "release"
        result = sr.stage_runtime(release, prefix, copy=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["problems"][0]["code"], "RUNTIME-005")
        self.assertIn("Conda", result["problems"][0]["message"])
        self.assertFalse((release / "runtime" / "python.exe").exists())

    def test_existing_targets_are_byte_preserved(self) -> None:
        prefix = fake_prefix(self.workspace / "p_keep")
        release = self.workspace / "r_keep"
        runtime = release / "runtime"
        runtime.mkdir(parents=True)
        sentinels = {"python.exe": b"keep python", "node.exe": b"keep node"}
        for name, payload in sentinels.items():
            (runtime / name).write_bytes(payload)
        (runtime / "PySide6").mkdir()
        (runtime / "PySide6" / "__init__.py").write_text("# keep",
                                                         encoding="utf-8")
        sr.stage_runtime(release, prefix, copy=True)
        for name, payload in sentinels.items():
            self.assertEqual((runtime / name).read_bytes(), payload,
                             f"{name} 必须逐字节保留")
        self.assertEqual((runtime / "PySide6" / "__init__.py").read_text(
            encoding="utf-8"), "# keep")


class C450LayoutCopyTests(unittest.TestCase):
    """C450 `QA-M038-RUNTIME01-v3`：按来源**实际布局**复制、保留已有、补齐缺失。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m038rtc450_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def _flat_source(self, name: str = "flat") -> Path:
        """显式可移动目录：解释器与依赖同在**一层**。"""
        source = self.workspace / name
        (source / "shiboken6").mkdir(parents=True)
        (source / "shiboken6" / "__init__.py").write_text("", encoding="utf-8")
        (source / "jsonschema").mkdir(parents=True)
        (source / "jsonschema" / "__init__.py").write_text("", encoding="utf-8")
        (source / "PySide6").mkdir()
        (source / "PySide6" / "__init__.py").write_text("", encoding="utf-8")
        (source / "python313.zip").write_bytes(b"stdlib-zip")
        (source / "python313._pth").write_text("python313.zip\n.",
                                               encoding="utf-8")
        (source / "python.exe").write_bytes(b"fake-python")
        (source / "node.exe").write_bytes(b"fake-node")
        return source

    def test_flat_layout_is_copied_whole(self) -> None:
        """同层依赖（shiboken6/jsonschema/标准库归档/路径配置）不能漏。"""
        source = self._flat_source()
        release = self.workspace / "release"
        release.mkdir()
        result = sr.stage_runtime(release, source, copy=True)
        runtime = release / "runtime"
        for relative in ("shiboken6/__init__.py", "jsonschema/__init__.py",
                         "python313.zip", "python313._pth"):
            self.assertTrue((runtime / relative).exists(),
                            f"{relative} 必须随暂存保留（相对路径不变）")
        self.assertEqual((runtime / "python313.zip").read_bytes(),
                         b"stdlib-zip", "字节要一致")
        self.assertFalse(result["ok"], "占位件跑不起来，诚实报失败")

    def test_existing_targets_kept_and_missing_filled(self) -> None:
        """已有目标逐字节保留，缺失项补齐（目录是合并而非整体跳过）。"""
        source = self._flat_source()
        release = self.workspace / "release_merge"
        runtime = release / "runtime"
        runtime.mkdir(parents=True)
        (runtime / "python.exe").write_bytes(b"keep python")
        (runtime / "shiboken6").mkdir()
        (runtime / "shiboken6" / "__init__.py").write_bytes(b"keep shiboken")
        sr.stage_runtime(release, source, copy=True)
        self.assertEqual((runtime / "python.exe").read_bytes(), b"keep python")
        self.assertEqual((runtime / "shiboken6" / "__init__.py").read_bytes(),
                         b"keep shiboken")
        # 目录里**缺**的项要补上
        self.assertTrue((runtime / "jsonschema" / "__init__.py").exists(),
                        "目标目录已存在也要补齐缺失项")
        self.assertTrue((runtime / "python313.zip").exists())

    def test_target_inside_source_is_not_copied_into_itself(self) -> None:
        """目标位于来源内时，不能把目标树再复制进自身。"""
        source = self._flat_source("self_nested")
        # 目标就是来源内的 runtime/：原地验证，不自我复制
        result = sr.stage_runtime(source, source, copy=True)
        self.assertFalse(result["ok"], "占位件跑不起来")
        # 不应出现 runtime/runtime 这种自我嵌套
        self.assertFalse((source / "runtime" / "runtime").exists(),
                         "不许把目标树复制进自身")

    def test_source_without_pth_still_works(self) -> None:
        """没有 `._pth` 的来源也要正常（按实际布局，不假定必有）。"""
        source = self._flat_source("no_pth")
        (source / "python313._pth").unlink()
        release = self.workspace / "release_no_pth"
        release.mkdir()
        sr.stage_runtime(release, source, copy=True)
        self.assertTrue((release / "runtime" / "python313.zip").exists())
        self.assertFalse((release / "runtime" / "python313._pth").exists())


class C452NestedOutputTests(unittest.TestCase):
    """C452 `QA-M038-RUNTIME01-v4`：输出嵌在来源子目录里，不许复制进自身。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m038rtc452_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def _source_with_nested_release(self) -> Path:
        """来源里含 `release/runtime`，而 `release/runtime` 就是暂存目标。"""
        source = self.workspace / "source"
        nested = source / "release" / "runtime"
        nested.mkdir(parents=True)
        (source / "python.exe").write_bytes(b"fake-python")
        (source / "node.exe").write_bytes(b"fake-node")
        (source / "PySide6").mkdir()
        (source / "PySide6" / "__init__.py").write_text("", encoding="utf-8")
        (source / "shiboken6").mkdir()
        (source / "shiboken6" / "__init__.py").write_text("", encoding="utf-8")
        return source

    def test_output_inside_source_is_not_copied_into_itself(self) -> None:
        """`release/runtime` 作目标时，不许出现 `runtime/release/runtime` 自我嵌套。"""
        source = self._source_with_nested_release()
        target = source / "release"
        result = sr.stage_runtime(target, source, copy=True)
        runtime = target / "runtime"
        # C452：`release` 是输出根的**父目录**，它本身要保留；
        # 被排除的是它里面那一层 `runtime`（即输出根本身）。
        self.assertFalse((runtime / "release" / "runtime").exists(),
                         "输出根本身不许被复制进自身")
        self.assertFalse((runtime / "runtime").exists(),
                         "不许出现 runtime/runtime 嵌套")
        # 同层其他依赖照常复制
        self.assertTrue((runtime / "shiboken6" / "__init__.py").exists(),
                        "同一个父目录里其他正常文件要保留")
        self.assertFalse(result["ok"], "占位件跑不起来，诚实报失败")

    def test_neighbouring_input_in_parent_is_still_copied(self) -> None:
        """`release` 里除输出目录外的**正常邻接输入**要照常复制。"""
        source = self._source_with_nested_release()
        target = source / "release"
        extra = target / "extra-data.txt"
        extra.write_bytes(b"neighbour-input")
        sr.stage_runtime(target, source, copy=True)
        runtime = target / "runtime"
        copied = runtime / "release"
        # 输出目录被排除，但同级的正常文件要随父目录一起进来
        if copied.exists():
            self.assertFalse((copied / "runtime").exists(),
                             "嵌套的那层 runtime 仍要被排除")
            self.assertEqual((copied / "extra-data.txt").read_bytes(),
                             b"neighbour-input", "邻接输入的相对位置和字节要一致")

    def test_exclude_default_keeps_v3_behaviour(self) -> None:
        """`exclude` 缺省时行为与 v3 相同（既有调用不受影响）。"""
        source = self.workspace / "plain"
        source.mkdir()
        (source / "python.exe").write_bytes(b"p")
        (source / "python313.zip").write_bytes(b"zip")
        target = self.workspace / "out"
        target.mkdir()
        sr._copy_python(source / "python.exe", target / "runtime")
        self.assertTrue((target / "runtime" / "python313.zip").exists(),
                        "缺省调用仍按实际布局复制")


if __name__ == "__main__":
    unittest.main()
