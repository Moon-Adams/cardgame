"""M037 Windows 构建入口回归（`tools/build_native.py`）。

行内：构建入口 `build(manifest, output_dir)` → 发行目录、依赖版本与失败阶段；
清单含 Qt、冻结 schema、Python 内核与随产品文件；首次构建只用已批准可用的依赖。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_build_native
```
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build_native as bn  # noqa: E402


GOOD_VERSIONS = {"python": "3.13.9", "qt": "6.9.3", "node": "v22.13.1"}


class ManifestTests(unittest.TestCase):
    @staticmethod
    def _entry(manifest: dict, identifier: str) -> dict:
        """按 `id` 取条目（C382 起条目顺序会随发行布局调整，别按下标写死）。"""
        return next(one for one in manifest["entries"]
                    if one.get("id") == identifier)

    def test_default_manifest_valid(self) -> None:
        manifest = bn.default_manifest(ROOT)
        self.assertEqual(bn.validate_manifest(manifest), [])
        ids = [one["id"] for one in manifest["entries"]]
        self.assertEqual(ids, ["kernel", "author-agent", "rules", "tools", "schema",
                               "samples", "project-model", "editor", "node-runtime"],
                         "M037：网页入口改由 tools 树 + packages 树承载，"
                         "不再有独立的 web 副本")

    def test_manifest_is_serializable(self) -> None:
        manifest = bn.default_manifest(ROOT)
        payload = {k: v for k, v in manifest.items() if not k.startswith("_")}
        self.assertIn("cardgame-native", json.dumps(payload))

    def test_missing_source_reported(self) -> None:
        manifest = bn.default_manifest(ROOT)
        self._entry(manifest, "samples")["sources"] = ["没有这个文件.json"]
        problems = bn.validate_manifest(manifest)
        self.assertTrue(problems)
        self.assertIn("来源不存在", problems[0])

    def test_duplicate_id_reported(self) -> None:
        manifest = bn.default_manifest(ROOT)
        self._entry(manifest, "rules")["id"] = "kernel"
        self.assertTrue(any("重复" in one
                            for one in bn.validate_manifest(manifest)))

    def test_escaping_target_rejected(self) -> None:
        manifest = bn.default_manifest(ROOT)
        manifest["entries"][0]["target"] = "../逃出"
        self.assertTrue(any(".." in one
                            for one in bn.validate_manifest(manifest)))

    def test_empty_entries_rejected(self) -> None:
        self.assertTrue(bn.validate_manifest({"entries": []}))

    def test_not_a_mapping(self) -> None:
        self.assertTrue(bn.validate_manifest(None))


class VersionTests(unittest.TestCase):
    def test_major_parsing(self) -> None:
        self.assertEqual(bn._major("v22.13.1"), "22", "node 带 v 前缀")
        self.assertEqual(bn._major("6.9.3"), "6")
        self.assertEqual(bn._major("3.13.9"), "3")
        self.assertIsNone(bn._major("abc"))

    def test_matching_major_accepted(self) -> None:
        problems: list[str] = []
        bn._check_requires({"node": "22", "python": "3.13", "qt": "6"},
                           GOOD_VERSIONS, problems)
        self.assertEqual(problems, [],
                         "v22.13.1 与 22 是同一主版本，不该判不符")

    def test_mismatched_major_rejected(self) -> None:
        problems: list[str] = []
        bn._check_requires({"node": "20"}, GOOD_VERSIONS, problems)
        self.assertTrue(problems)
        self.assertIn("版本不符", problems[0])

    def test_missing_dependency_reported(self) -> None:
        problems: list[str] = []
        bn._check_requires({"node": "22"}, {"node": None}, problems)
        self.assertTrue(problems)
        self.assertIn("缺少依赖", problems[0])


class PrepareBoundaryTests(unittest.TestCase):
    """C382/C384 M037 写盘边界：绝不能先删掉作者已有的发行目录。"""

    def setUp(self) -> None:
        self.holder = Path(tempfile.mkdtemp(prefix="m037b_"))
        self.out = self.holder / "dist"

    def tearDown(self) -> None:
        shutil.rmtree(self.holder, ignore_errors=True)

    def _manifest(self) -> dict:
        source = self.holder / "payload.txt"
        source.write_text("payload", encoding="utf-8")
        return {"entries": [{"id": "x", "kind": "files", "target": "a",
                             "sources": [source.name]}],
                "_root": str(self.holder)}

    def test_non_empty_output_dir_refused_and_files_kept(self) -> None:
        """已有非空输出目录：在**改动前**拒绝，已有文件一个不丢。"""
        self.out.mkdir()
        sentinel = self.out / "sentinel.txt"
        sentinel.write_text("keep me", encoding="utf-8")
        result = bn.build(self._manifest(), self.out, versions=GOOD_VERSIONS)
        self.assertFalse(result.ok, "非空目录必须拒")
        self.assertEqual(result.stage, "prepare")
        self.assertIn("不是空的", result.diagnostics[0])
        self.assertTrue(sentinel.exists(), "已有文件必须保留")
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep me")

    def test_empty_output_dir_still_builds(self) -> None:
        """对照：空目录可以正常构建。"""
        self.out.mkdir()
        result = bn.build(self._manifest(), self.out, versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)

    def test_absent_output_dir_still_builds(self) -> None:
        result = bn.build(self._manifest(), self.out, versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)

    def test_hostile_targets_refused_at_validate(self) -> None:
        """绝对盘符、UNC、根路径与逃出发行根的 target 在 validate 就拒。"""
        for target in ("C:\\Windows", "\\\\server\\share", "/etc",
                       "a/../../b"):
            manifest = {"entries": [{"id": "x", "kind": "files",
                                     "target": target, "sources": []}],
                        "_root": str(self.holder)}
            result = bn.build(manifest, self.out, versions=GOOD_VERSIONS)
            self.assertFalse(result.ok, f"{target} 必须拒")
            self.assertEqual(result.stage, "validate", target)
            self.assertFalse(self.out.exists(), f"{target} 失败后不该留下输出目录")


class ReleaseEntryTests(unittest.TestCase):
    """C382/C384 M037 后半：发行目录的实际入口与资源。"""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile as _tempfile
        cls.holder = Path(_tempfile.mkdtemp(prefix="m037entry_"))
        # 用**中文目录名**，因为目标场景就是中文输出路径
        cls.release = cls.holder / "发行 中文目录"
        cls.result = bn.build(bn.default_manifest(ROOT), cls.release,
                              versions=GOOD_VERSIONS)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.holder, ignore_errors=True)

    def test_build_succeeded(self) -> None:
        self.assertTrue(self.result.ok, self.result.diagnostics)

    def test_launcher_files_are_written(self) -> None:
        self.assertTrue((self.release / "launcher.py").exists(),
                        "要能自定位的 Python 入口")
        cmd = self.release / "打开物料窗.cmd"
        self.assertTrue(cmd.exists(), "要有 Windows 可双击入口")
        self.assertIn("%~dp0", cmd.read_text(encoding="utf-8"),
                      "启动器必须按自身目录定位发行根，不依赖 cwd")

    def test_kernel_sits_where_it_can_find_the_schema(self) -> None:
        """内核用 `parents[2]/packages/contracts/schema` 找冻结契约。

        所以内核必须在 `python/native_author/`，冻结 schema 必须在
        `<发行根>/packages/contracts/schema`（C382「按真实读方所需的相对位置」）。
        """
        kernel = self.release / "python" / "native_author"
        self.assertTrue(kernel.is_dir(), "内核应放在 python/native_author")
        expected = kernel.parents[1] / "packages" / "contracts" / "schema"
        self.assertTrue(expected.is_dir(),
                        f"读方算出来的位置应有冻结 schema：{expected}")
        self.assertTrue((expected / "native-author" / "1.0.0").is_dir())

    def test_release_resolves_its_own_imports(self) -> None:
        """在**干净子进程**里、只以发行根为工作区，导入必须成功且指向发行副本。"""
        import subprocess
        source = (
            "import os, sys, pathlib, runpy\n"
            "from unittest.mock import patch\n"
            "root = pathlib.Path(sys.argv[1]).resolve()\n"
            "launcher = runpy.run_path(str(root / 'launcher.py'))\n"
            "node = root / 'runtime' / 'node.exe'\n"
            "node.parent.mkdir()\n"
            "node.touch()\n"
            "launcher['prepare']()\n"
            "from native_author import material_document as md, app\n"
            "from python.author_agent import tools\n"
            "import rules_v1\n"
            "assert all(pathlib.Path(m.__file__).is_relative_to(root)\n"
            "           for m in (md, app, tools, rules_v1))\n"
            "assert md._CONTRACT_DIR.exists()\n"
            "assert os.environ['CARDGAME_PYTHON'] == sys.executable\n"
            "assert pathlib.Path(os.environ['PATH'].split(os.pathsep)[0]) == node.parent\n"
            "with patch.object(app, 'main', return_value=37) as open_author:\n"
            "    assert launcher['main'](['--rules', 'test.json']) == 37\n"
            "    open_author.assert_called_once_with(['--rules', 'test.json'])\n"
        )
        probe = self.release / "_probe.py"
        probe.write_text(source, encoding="utf-8")
        outside = self.release.parent / "other-workdir"
        outside.mkdir()
        run = subprocess.run(
            [sys.executable, "-I", "-B", str(probe), str(self.release)],
            capture_output=True, text=True, cwd=str(outside))
        self.assertEqual(run.returncode, 0, run.stderr[-1000:])

    def test_no_pycache_in_release(self) -> None:
        junk = list(self.release.rglob("__pycache__"))
        self.assertEqual(junk, [], "发行目录不该带 __pycache__")


class BuildTests(unittest.TestCase):
    @staticmethod
    def _entry(manifest: dict, identifier: str) -> dict:
        return next(one for one in manifest["entries"]
                    if one.get("id") == identifier)

    def setUp(self) -> None:
        self.holder = Path(tempfile.mkdtemp(prefix="m037_"))
        self.out = self.holder / "dist"

    def tearDown(self) -> None:
        shutil.rmtree(self.holder, ignore_errors=True)

    def test_real_build_produces_release_dir(self) -> None:
        """**真实构建**：把内核、schema、样例、网页复制到发行目录。"""
        result = bn.build(bn.default_manifest(ROOT), self.out,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.stage, "done")
        self.assertGreater(result.copied, 100, "应复制大量内核文件")
        names = sorted(one.name for one in self.out.iterdir())
        for required in ("python", "packages", "examples",
                         "node_modules", "tools", "launcher.py",
                         "打开物料窗.cmd"):
            self.assertIn(required, names)
        self.assertTrue(list((self.out / "python" / "native_author").glob("*.py")))

    def test_build_writes_manifest_copy_for_m038(self) -> None:
        result = bn.build(bn.default_manifest(ROOT), self.out,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        stamp = json.loads(
            (self.out / "build-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(stamp["name"], "cardgame-native")
        self.assertEqual(stamp["versions"]["node"], "v22.13.1",
                         "清单副本要记实际版本供 M038 复用")

    def test_versions_reported(self) -> None:
        result = bn.build(bn.default_manifest(ROOT), self.out,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        for key in ("python", "qt", "node"):
            self.assertIn(key, result.versions)

    def test_validate_failure_does_not_create_output(self) -> None:
        manifest = bn.default_manifest(ROOT)
        self._entry(manifest, "samples")["sources"] = ["没有.json"]
        result = bn.build(manifest, self.out, versions=GOOD_VERSIONS)
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "validate")
        self.assertFalse(self.out.exists(), "校验不过不该建目录")

    def test_version_mismatch_blocks_build(self) -> None:
        result = bn.build(bn.default_manifest(ROOT), self.out,
                          versions={"python": "3.13.9", "qt": "6.9.3",
                                    "node": "v20.0.0"})
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "validate")
        self.assertFalse(self.out.exists())

    def test_excludes_applied(self) -> None:
        result = bn.build(bn.default_manifest(ROOT), self.out,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        copies = list((self.out / "python" / "native_author").rglob("__pycache__"))
        self.assertEqual(copies, [], "清单的 exclude 要生效")

    def test_schema_is_frozen_copy_not_symlink(self) -> None:
        """冻结 schema 必须是**复制**，发行目录不能依赖仓库路径。"""
        result = bn.build(bn.default_manifest(ROOT), self.out,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        source = ROOT / "packages/contracts/schema"
        copied = self.out / "packages/contracts/schema"
        self.assertEqual(sorted(p.name for p in source.iterdir()),
                         sorted(p.name for p in copied.iterdir()))


class CommandLineTests(unittest.TestCase):
    def test_main_reports_json_and_exit_code(self) -> None:
        holder = Path(tempfile.mkdtemp(prefix="m037cli_"))
        try:
            out = holder / "dist"
            code = bn._main([str(out)])
            self.assertIn(code, (0, 1), "命令行要给出确定的退出码")
        finally:
            shutil.rmtree(holder, ignore_errors=True)


class WebManifestTests(unittest.TestCase):
    """C392/C415 `QA-M037-WEB-MANIFEST01`：网页入口必须能在独立目录真跑。"""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile as _tempfile
        cls.holder = Path(_tempfile.mkdtemp(prefix='m037web_'))
        # 刻意放在系统临时目录：与开发仓库**没有**父级关系
        cls.release = cls.holder / '发行 独立目录'
        cls.result = bn.build(bn.default_manifest(ROOT), cls.release,
                              versions=GOOD_VERSIONS)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.holder, ignore_errors=True)

    def test_build_succeeded(self) -> None:
        self.assertTrue(self.result.ok, self.result.diagnostics)

    def test_no_standalone_web_copy(self) -> None:
        """`web/` 同名副本必须**不再**存在（它无法独立运行）。"""
        self.assertFalse((self.release / 'web').exists(),
                         "不能保留无法独立运行的 web 副本")

    def test_official_entry_is_present(self) -> None:
        self.assertTrue(
            (self.release / 'tools' / 'serve_editor.mjs').is_file(),
            "正式入口应在 tools/")

    def test_entry_dependencies_are_present(self) -> None:
        """脚本 `import` 的相对路径与已锁定依赖都要在。"""
        self.assertTrue((self.release / 'tools' / 'compile_bridge.mjs').is_file())
        self.assertTrue(
            (self.release / 'tools' / 'region_event_bridge.mjs').is_file())
        self.assertTrue(
            (self.release / 'packages' / 'project-model' / 'src')
            .is_dir(), "脚本按 ../packages/project-model/src 引用")
        self.assertTrue(
            (self.release / 'packages' / 'editor' / 'public' /
             'index.html').is_file())
        self.assertTrue(
            (self.release / 'packages' / 'editor' / 'public' /
             'local-player.html').is_file())
        self.assertTrue((self.release / 'node_modules' / 'typescript').is_dir(),
                        "serve_editor 直接 import typescript")
        self.assertTrue(
            (self.release / 'packages' / 'project-model' / 'node_modules' /
             'ajv').is_dir(), "validate.ts 运行时要 ajv")

    def test_frozen_schema_is_present(self) -> None:
        self.assertTrue(
            (self.release / 'packages' / 'contracts' / 'schema' /
             'rules-v1' / '0.2.9' / 'author-package.schema.json').is_file())


class _ReleaseFixture(unittest.TestCase):
    """M038 共享夹具：真的构建一次发行目录，供两组用例复用。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.workspace = Path(tempfile.mkdtemp(prefix="m038record_"))
        cls.release = cls.workspace / "release"
        result = bn.build(bn.default_manifest(ROOT), cls.release,
                          versions=GOOD_VERSIONS)
        assert result.ok, result.diagnostics

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.workspace, ignore_errors=True)


class ReleaseRecordTests(_ReleaseFixture):
    """M038：发行**身份**、**版本**与**发行内路径**要能只读一个文件就知道。"""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.record = json.loads(
            (cls.release / "release.json").read_text(encoding="utf-8"))

    def test_identity_and_versions_recorded(self) -> None:
        self.assertEqual(self.record["name"], "cardgame-native")
        self.assertEqual(self.record["schemaVersion"], "0.2.9")
        self.assertEqual(self.record["identity"], "cardgame-native@0.2.9")
        self.assertEqual(self.record["versions"], GOOD_VERSIONS,
                         "记录的必须是**实际**版本，不是 requires 的期望值")

    def test_requires_kept_alongside_actual(self) -> None:
        """期望与实测分开记：干净机上要能区分"要求"和"这套发行实测"。"""
        self.assertEqual(self.record["requires"],
                         {"python": "3.13", "qt": "6.9", "node": "22"})

    def test_paths_are_relative_to_release_root(self) -> None:
        """**不含绝对路径**：发行目录会被整体移动。"""
        for key, value in self.record["paths"].items():
            self.assertNotIn(":", value, f"{key} 不应含盘符")
            self.assertFalse(Path(value).is_absolute(), f"{key} 不应是绝对路径")
        self.assertEqual(self.record["paths"]["entry"], "launcher.py")
        self.assertEqual(self.record["paths"]["webServer"],
                         "tools/serve_editor.mjs")
        self.assertEqual(self.record["paths"]["samples"], "examples")

    def test_service_host_is_bundled_python(self) -> None:
        """「服务子进程须使用发行 Python」：记录里点名发行内解释器。"""
        self.assertEqual(self.record["paths"]["python"], "runtime/python.exe")
        self.assertEqual(self.record["paths"]["serviceEntry"], "serve.py")


class ServiceLauncherTests(_ReleaseFixture):
    """M038：原生作者入口，宿主用**发行内 Python**并负责关窗回收。"""

    def test_service_files_are_written(self) -> None:
        self.assertFalse((self.release / "打开网页编辑器.cmd").exists())
        for name in ("serve.py", "打开规则编辑器.cmd", "打开物料窗.cmd"):
            self.assertTrue((self.release / name).is_file(), name)

    def test_service_host_uses_its_own_interpreter(self) -> None:
        """宿主脚本不写死 `python`：它用 `sys.executable`（= 启动它的发行解释器）。"""
        text = (self.release / "serve.py").read_text(encoding="utf-8")
        self.assertIn("sys.executable", text)
        self.assertNotIn('"python"', text, "不得调用全局 python")

    def test_rules_cmd_prefers_bundled_python(self) -> None:
        text = (self.release / "打开规则编辑器.cmd").read_text(encoding="utf-8")
        self.assertIn(r"runtime\python.exe", text, "优先发行内解释器")
        self.assertIn("--rules", text)
        self.assertIn("launcher.py", text)

    def test_service_host_reaps_child(self) -> None:
        """关窗回收：退出路径必须 terminate/kill 子进程，不留孤儿。"""
        text = (self.release / "serve.py").read_text(encoding="utf-8")
        self.assertIn("terminate()", text)
        self.assertIn("finally:", text)

    def test_service_host_points_at_real_server(self) -> None:
        text = (self.release / "serve.py").read_text(encoding="utf-8")
        self.assertIn("serve_editor.mjs", text)
        self.assertTrue(
            (self.release / "tools" / "serve_editor.mjs").is_file())


class ChinesePathTests(unittest.TestCase):
    """M038：**中文路径**下构建与重开（发行目录会被放到中文路径）。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m038中文_"))
        self.release = self.workspace / "发行 目录" / "带 空格"
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def test_build_into_chinese_path(self) -> None:
        result = bn.build(bn.default_manifest(ROOT), self.release,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertTrue((self.release / "release.json").is_file())
        self.assertTrue((self.release / "launcher.py").is_file())
        record = json.loads(
            (self.release / "release.json").read_text(encoding="utf-8"))
        self.assertEqual(record["identity"], "cardgame-native@0.2.9")

    def test_release_still_resolves_its_imports(self) -> None:
        """中文路径下发行仍能自解析（`parents[2]` 落在发行根）。"""
        result = bn.build(bn.default_manifest(ROOT), self.release,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)
        probe = (
            "import sys\n"
            f"sys.path.insert(0, {str(self.release / 'python')!r})\n"
            f"sys.path.insert(0, {str(self.release)!r})\n"
            "from native_author import rules_document as rd\n"
            "print(rd.document_schema_dir('0.2.9'))\n")
        import subprocess
        done = subprocess.run([sys.executable, "-B", "-c", probe],
                              capture_output=True, text=True, timeout=180,
                              encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("packages", done.stdout)

    def test_old_project_save_as_and_reopen_in_chinese_path(self) -> None:
        """**中文路径旧图包另存重开**——用**发行自带的内核**跑，不是仓库的。

        这是 C416-F 点名的第二项。特征是：解释器路径、内核路径、工程路径
        **三者都含中文与空格**，且必须由发行内的 `native_author` 完成读写。
        """
        import subprocess
        result = bn.build(bn.default_manifest(ROOT), self.release,
                          versions=GOOD_VERSIONS)
        self.assertTrue(result.ok, result.diagnostics)

        # 随包样例（发行目录里的那一份）作为"旧图包"来源
        bundled = self.release / "examples" / "playable-0.2.9.json"
        self.assertTrue(bundled.is_file(), "发行里要带随包样例")
        target = self.workspace / "另存 出的" / "旧图包 副本.json"
        target.parent.mkdir(parents=True, exist_ok=True)

        script = (
            "import json, sys\n"
            f"sys.path.insert(0, {str(self.release / 'python')!r})\n"
            f"sys.path.insert(0, {str(self.release)!r})\n"
            "from native_author import rules_document as rd\n"
            f"text = open({str(bundled)!r}, encoding='utf-8').read()\n"
            "first = rd.read_rules_project(text)\n"
            "assert first.ok, first.diagnostics\n"
            f"saved = rd.save_rules_project(first.package, {str(target)!r})\n"
            "assert saved.ok, saved.diagnostics\n"
            f"again = rd.read_rules_project(open({str(target)!r}, encoding='utf-8').read())\n"
            "assert again.ok, again.diagnostics\n"
            "print(json.dumps({\n"
            "  'same': json.dumps(first.package, sort_keys=True, ensure_ascii=False)\n"
            "        == json.dumps(again.package, sort_keys=True, ensure_ascii=False),\n"
            "  'packageId': again.package['document']['packageId'],\n"
            "  'schemaVersion': again.package['document']['schemaVersion'],\n"
            "}, ensure_ascii=False))\n")

        done = subprocess.run([sys.executable, "-B", "-c", script],
                              capture_output=True, text=True, timeout=300,
                              encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stderr[-1200:])
        report = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(report["same"], "另存重开后内容要一致")
        self.assertEqual(report["schemaVersion"], "0.2.9")
        self.assertTrue(target.is_file(), "另存的文件要真的落在中文路径上")
        self.assertGreater(target.stat().st_size, 0)


class ServeHostTests(unittest.TestCase):
    """C420 `QA-M038-SERVICE01`：发行服务的启动、解释器传递与失败退出。"""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile as _tempfile
        cls.holder = Path(_tempfile.mkdtemp(prefix='m038host_'))
        cls.release = cls.holder / '发行 中文目录'
        cls.result = bn.build(bn.default_manifest(ROOT), cls.release,
                              versions=GOOD_VERSIONS)

    @classmethod
    def tearDownClass(cls) -> None:
        import shutil as _shutil
        _shutil.rmtree(cls.holder, ignore_errors=True)

    def test_serve_py_is_generated(self) -> None:
        self.assertTrue(self.result.ok, self.result.diagnostics)
        self.assertTrue((self.release / 'serve.py').is_file())

    def test_serve_module_uses_real_entry_and_flags(self) -> None:
        """模板要指实际清单路径，并带 `--experimental-strip-types`。"""
        text = bn.SERVE_PY
        self.assertIn('ROOT / "tools" / "serve_editor.mjs"', text)
        self.assertNotIn('"web" / "serve_editor.mjs"', text,
                         "旧 web 示例路径必须改掉")
        self.assertIn('"--experimental-strip-types"', text)

    def test_serve_module_passes_python_interpreter(self) -> None:
        """要把 `CARDGAME_PYTHON` 设为 `sys.executable` 并传环境副本。"""
        text = bn.SERVE_PY
        self.assertIn('env["CARDGAME_PYTHON"] = sys.executable', text)
        self.assertIn("env = dict(os.environ)", text)

    def test_child_receives_real_interpreter(self) -> None:
        """**真实取证**：由 serve.py 拉起子进程，读它实际收到的值。"""
        release = self.release
        probe = release / 'tools' / 'env_probe.mjs'
        probe.write_text(
            'console.log("editor page: http://127.0.0.1:" + '
            'process.argv[2] + "/");\n'
            'console.log("CHILD_CARDGAME_PYTHON=" + '
            '(process.env.CARDGAME_PYTHON || ""));\n'
            'setTimeout(() => process.exit(0), 300);\n', encoding='utf-8')
        target = release / 'serve.py'
        original = target.read_text(encoding='utf-8')
        target.write_text(
            original.replace('SERVER = ROOT / "tools" / "serve_editor.mjs"',
                             'SERVER = ROOT / "tools" / "env_probe.mjs"'),
            encoding='utf-8')
        try:
            log = self.holder / 'probe.log'
            env = dict(os.environ)
            env.pop('PYTHONPATH', None)
            with open(log, 'w', encoding='utf-8', errors='replace') as handle:
                subprocess.run([sys.executable, '-B', str(target)],
                               cwd=str(release), stdout=handle,
                               stderr=subprocess.STDOUT, env=env, timeout=120)
            output = log.read_text(encoding='utf-8', errors='replace')
        finally:
            target.write_text(original, encoding='utf-8')
        lines = [one for one in output.splitlines()
                 if one.startswith('CHILD_CARDGAME_PYTHON=')]
        self.assertTrue(lines, f"子进程没有报告环境：{output[-300:]}")
        self.assertEqual(lines[0].split('=', 1)[1], sys.executable,
                         "子进程收到的解释器路径必须等于 sys.executable")

    def test_serve_keeps_child_output_for_early_exit(self) -> None:
        """C443 `QA-M038-SERVICE01-v3`：读就绪标记时不能用完就丢。

        `communicate` 只能读到**剩余**输出；早退前 node 打的那几行错误
        如果被 `read_editor_url` 直接丢弃，就再也拿不回来了。
        """
        text = bn.SERVE_PY
        self.assertIn("keep", text, "要能把非就绪行暂存下来")
        body = text.split("def main()", 1)[1]
        # 早退分支里必须把暂存内容与剩余输出都打出来
        early = body.split("if reported is None or not alive:", 1)[1]
        early = early.split("return 1", 1)[0]
        self.assertIn("seen", early, "早退分支要引用暂存内容")
        self.assertIn("communicate", early, "剩余输出也要打")
        # 暂存要有界
        self.assertIn("del keep[:-", text, "暂存要有上限")
        # 模板本身必须是可编译的 Python（C443 实测踩过转义被解开的问题）
        import ast
        ast.parse(text)


        """C421 `QA-M038-SERVICE01-v2`：先认自己的 stdout，再请求页面。

        端口可能在 `pick_port()` 与 node 绑定之间被别人抢占；只要还按
        "回环地址返回 200" 判断，就会把无关服务当成编辑器打开。
        """
        text = bn.SERVE_PY
        self.assertIn("def read_editor_url", text, "要有从 stdout 读地址的函数")
        self.assertIn("EDITOR_LINE", text)
        # main 里的次序：读自己的 stdout → 查子进程存活 → 才 wait_ready
        body = text.split("def main()", 1)[1]
        reported = body.index("read_editor_url(process")
        alive = body.index("process.poll() is None")
        ready = body.index("wait_ready(url")
        self.assertLess(reported, ready, "必须先读自己的 stdout 再请求")
        self.assertLess(alive, ready, "必须先确认子进程还活着再请求")

    def test_serve_refuses_when_child_exits_early(self) -> None:
        """子进程早退时非零返回、不打开别的服务。"""
        text = bn.SERVE_PY
        body = text.split("def main()", 1)[1]
        self.assertIn("return 1", body, "早退要非零返回")
        self.assertIn("webbrowser.open", text)
        # `webbrowser.open` 只能出现在确认之后就绪之后
        opened = body.index("webbrowser.open")
        self.assertLess(body.index("read_editor_url(process"), opened)


        """缺服务入口 -> 非零退出并保留错误。"""
        broken = self.holder / 'broken'
        broken.mkdir(exist_ok=True)
        (broken / 'serve.py').write_text(bn.SERVE_PY, encoding='utf-8')
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        done = subprocess.run([sys.executable, '-B', str(broken / 'serve.py')],
                              cwd=str(broken), capture_output=True, text=True,
                              encoding='utf-8', errors='replace', env=env,
                              timeout=120)
        self.assertNotEqual(done.returncode, 0, "启动失败必须非零退出")
        self.assertIn('缺少网页服务入口', done.stderr or '')


if __name__ == "__main__":
    unittest.main()
