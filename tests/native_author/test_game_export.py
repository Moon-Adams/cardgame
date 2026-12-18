"""M009a ② 导出回归（`game_export`）。

行内要求：走 M008 的 `assemble_project`，按 `exportContainerText` 写一份 0.2.9
`cardgame-project`，**携带素材**，返回路径或诊断，**失败保旧文件**。

契约要点（`projectFile.ts exportContainerText`）：
- 有素材 → `cardgame-project` 容器，**保持原 author 的 schemaVersion/packageId**；
- `document.assets` 与内容**一一对应且摘要/类型匹配**，否则返回诊断、不写半包；
- 没有素材 → 导出**原作者 JSON**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_game_export
```
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import game_export as ge  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

PLAYABLE = ROOT / "python/native/examples/playable-0.2.9.json"


def playable() -> dict:
    result = rd.read_rules_project(PLAYABLE.read_text(encoding="utf-8"))
    assert result.ok, result.diagnostics
    return result.package


class ExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="m009a_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_exports_container_with_assets(self) -> None:
        target = self.directory / "样例.json"
        result = ge.export_sample(playable(), target)
        self.assertTrue(result.ok, result.diagnostics)
        body = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(body["format"], "cardgame-project")
        self.assertEqual(body["formatVersion"], "1.0.0")
        self.assertEqual(sorted(body), ["document", "files", "format",
                                        "formatVersion"])
        self.assertEqual(len(body["files"]), 1)
        self.assertEqual(body["files"][0]["packagePath"], "assets/pawn.png")

    def test_keeps_author_identity_and_version(self) -> None:
        project = playable()
        target = self.directory / "样例.json"
        self.assertTrue(ge.export_sample(project, target).ok)
        body = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(body["document"]["schemaVersion"], "0.2.9")
        self.assertEqual(body["document"]["packageId"],
                         project["document"]["packageId"])

    def test_carries_original_image_bytes(self) -> None:
        project = playable()
        source = project["materialImports"][0]["files"][0]["dataBase64"]
        target = self.directory / "样例.json"
        self.assertTrue(ge.export_sample(project, target).ok)
        body = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(body["files"][0]["dataBase64"], source,
                         "必须带**原图字节**")

    def test_missing_bytes_is_diagnosed_not_half_written(self) -> None:
        project = playable()
        # 把字节清掉，但声明还在 → 必须拒
        project["materialImports"][0]["files"] = []
        target = self.directory / "不该生成.json"
        result = ge.export_sample(project, target)
        self.assertFalse(result.ok)
        self.assertFalse(target.exists(), "不许写出半个包")
        joined = " ".join(str(one) for one in result.diagnostics)
        # 装配比导出更早拦住（更好）：声明与文件不能一一对应
        self.assertTrue("asset/file mismatch" in joined
                        or "没有任何文件提供字节" in joined, joined)

    def test_digest_mismatch_is_diagnosed(self) -> None:
        project = playable()
        project["materialImports"][0]["files"][0]["contentDigest"] = "sha256:beef"
        target = self.directory / "不该生成.json"
        result = ge.export_sample(project, target)
        self.assertFalse(result.ok)
        self.assertFalse(target.exists())
        joined = " ".join(str(one) for one in result.diagnostics)
        # 摘要格式/一致性由更早的装配与契约校验拦住
        self.assertTrue("contentDigest" in joined or "不一致" in joined, joined)

    def test_failure_keeps_old_file(self) -> None:
        target = self.directory / "已有.json"
        target.write_text("旧内容", encoding="utf-8")
        broken = playable()
        broken["materialImports"][0]["files"] = []
        result = ge.export_sample(broken, target)
        self.assertFalse(result.ok)
        self.assertEqual(target.read_text(encoding="utf-8"), "旧内容",
                         "失败必须保旧文件")

    def test_assembly_failure_blocks_export(self) -> None:
        project = playable()
        project["document"]["initialSetup"]["placements"] = [
            {"member": "ghost", "region": "table", "facing": "face_down"}]
        target = self.directory / "不该生成.json"
        result = ge.export_sample(project, target)
        self.assertFalse(result.ok, "装配不过就不该导出")
        self.assertFalse(target.exists())

    def test_no_assets_exports_author_json(self) -> None:
        """没有素材时导出**原作者 JSON**（不是容器）。

        注意：export_sample 先跑装配，而装配要求至少一个快照，
        所以这里直接验 container_text 的无素材分支。
        """
        project = playable()
        project["materialImports"] = []
        project["document"]["definitions"].append(
            {"kind": "material", "id": "plain", "body": {"materialKind": "pawn"}})
        project["document"]["initialSetup"]["materials"] = [
            {"id": "pawnA", "definitionId": "plain"}]
        text, problems = ge.container_text(project)
        self.assertEqual(problems, [])
        self.assertIsNotNone(text)
        body = json.loads(text)
        self.assertNotIn("formatVersion", body, "原作者 JSON 没有容器字段")
        self.assertIn("definitions", body)

    def test_export_writes_assembled_document_not_raw(self) -> None:
        """C378 `QA-M009A-EXPORT-ASSEMBLY01`：必须写出**装配后**的 document。

        v1 用原始 `applied_project.document`，于是容器里只有原文的 `table`，
        缺快照供给的 `token`／其他定义与素材声明；生产 reader 与 worker 随后报
        `COMPILE-011（pawnA.definitionId=token 未声明）`。
        """
        from native_author import rules_assembly as ra

        project = ra.load_sample_project()
        target = self.directory / "装配后导出.json"
        result = ge.export_sample(project, target)
        self.assertTrue(result.ok, result.diagnostics)
        body = json.loads(target.read_text(encoding="utf-8"))
        inner = body.get("document", body)
        ids = [one.get("id") for one in (inner.get("definitions") or [])]
        self.assertIn("token", ids, "原文就有的定义当然要在")
        self.assertIn("black", ids,
                      "快照供给的模板也必须出现在导出的 document 里")
        raw_ids = [one.get("id") for one
                   in (project["document"].get("definitions") or [])]
        self.assertNotIn("black", raw_ids,
                         "原始工程里没有 black —— 这正是 v1 丢定义的原因")
        self.assertGreater(len(ids), len(raw_ids),
                           "导出的定义数应多于原文（装配补齐了快照供给）")

    def test_exported_container_reloads(self) -> None:
        """导出的容器能被重新读回（document 部分仍合法）。"""
        target = self.directory / "样例.json"
        self.assertTrue(ge.export_sample(playable(), target).ok)
        body = json.loads(target.read_text(encoding="utf-8"))
        again = {"format": "cardgame-rules-project", "formatVersion": "1.0.0",
                 "document": body["document"],
                 "materialImports": playable()["materialImports"]}
        back = rd.read_rules_project(json.dumps(again, ensure_ascii=False))
        self.assertTrue(back.ok, back.diagnostics)


class FullExportTests(unittest.TestCase):
    """M032-EXPORT-C444：用**已检查过的那一代装配**导出完整游戏包。

    一张矩阵：通过、未校验、校验失败、摘要过期、写失败保旧、素材按装配输出。
    """

    def _project(self) -> dict:
        from native_author import rules_assembly as ra
        return ra.load_sample_project()

    def _checked(self, project: dict):
        from native_author import rules_assembly as ra
        from native_author import game_export as ge
        assembly = ra.assemble_project(project, include_dependencies=True)
        self.assertTrue(assembly.ok, assembly.diagnostics)
        return ge.CheckedExport(ge.project_digest(project), assembly)

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="m032exp_"))

    def tearDown(self) -> None:
        for one in self.directory.glob("*"):
            one.unlink()
        self.directory.rmdir()

    def test_exports_checked_generation(self) -> None:
        from native_author import game_export as ge
        project = self._project()
        target = self.directory / "游戏包.json"
        result = ge.export_game(project, target, self._checked(project))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertTrue(target.exists())
        body = json.loads(target.read_text(encoding="utf-8"))
        # 无素材 → 原作者 JSON；有素材 → cardgame-project 容器。两种都合法
        if body.get("format") == "cardgame-project":
            self.assertIn("document", body)
            self.assertIn("files", body)
        else:
            self.assertIn("definitions", body, "无素材时导出原 document")

    def test_refuses_without_check(self) -> None:
        from native_author import game_export as ge
        project = self._project()
        target = self.directory / "未校验.json"
        result = ge.export_game(project, target, None)
        self.assertFalse(result.ok)
        self.assertFalse(target.exists(), "被拒时不建文件")
        self.assertIn("完整包校验", result.diagnostics[0].message)

    def test_refuses_failed_assembly(self) -> None:
        from native_author import game_export as ge
        from native_author import rules_assembly as ra
        project = self._project()
        broken = ra.AssemblyResult(False, None, {}, [])
        target = self.directory / "失败.json"
        result = ge.export_game(
            project, target,
            ge.CheckedExport(ge.project_digest(project), broken))
        self.assertFalse(result.ok)
        self.assertIn("校验没有通过", result.diagnostics[0].message)

    def test_stale_digest_refused_and_target_kept(self) -> None:
        """校验后工程变了 → 拒绝，且**目标原字节不动**。"""
        from native_author import game_export as ge
        project = self._project()
        target = self.directory / "过期.json"
        target.write_bytes(b'{"old":true}')
        checked = self._checked(project)
        changed = json.loads(json.dumps(project))
        changed["document"]["revision"] = 99
        result = ge.export_game(changed, target, checked)
        self.assertFalse(result.ok)
        self.assertIn("发生了变化", result.diagnostics[0].message)
        self.assertEqual(target.read_bytes(), b'{"old":true}', "旧文件保留")

    def test_write_failure_keeps_old_bytes(self) -> None:
        from native_author import game_export as ge
        project = self._project()
        target = self.directory / "写失败.json"
        original = '{"原":"字节"}'.encode("utf-8")
        target.write_bytes(original)
        result = ge.export_game(project, target, self._checked(project),
                                writer=lambda path, text: (False, "磁盘只读"))
        self.assertFalse(result.ok)
        self.assertIn("旧文件保留", result.diagnostics[0].message)
        self.assertEqual(target.read_bytes(), original)

    def test_digest_tracks_content(self) -> None:
        """摘要对**内容**敏感：同内容稳定，改一处就变。"""
        from native_author import game_export as ge
        project = self._project()
        first = ge.project_digest(project)
        self.assertEqual(first, ge.project_digest(
            json.loads(json.dumps(project))), "同内容稳定")
        for mutate in ("revision", "definition"):
            changed = json.loads(json.dumps(project))
            if mutate == "revision":
                changed["document"]["revision"] = 99
            else:
                changed["document"]["definitions"][0]["id"] = "改名了"
            self.assertNotEqual(first, ge.project_digest(changed),
                                f"改了 {mutate} 摘要必须变")

    def test_export_keeps_unsaved_state(self) -> None:
        """导出成功**不**把工程标干净（C432 口径）。"""
        from PySide6.QtWidgets import QApplication
        application = QApplication.instance() or QApplication([])
        from native_author import rules_assembly as ra
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        window.applied = ra.load_sample_project()
        self.assertTrue(window.run_full_preflight(), window.status_label.text())
        self.assertTrue(window.export_game_button.isEnabled())
        target = self.directory / "窗口导出.json"
        import native_author.rules_window as module
        original = module.QFileDialog.getSaveFileName
        module.QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (str(target), ""))
        try:
            self.assertTrue(window.export_game_dialog(),
                            window.status_label.text())
        finally:
            module.QFileDialog.getSaveFileName = original
        self.assertTrue(target.exists())
        self.assertIn("未保存", window.status_label.text())
        application.processEvents()


class C465AliasedAssetTests(unittest.TestCase):
    """C465：多个 assetId 可以指向同一个 `packagePath`。

    C465 原文：「`container_text` 对每个 assetId 保留声明和原有一致性检查，
    **实际 files 按 packagePath 收集一次**；相同内容的不同路径**分别输出**。」
    并且「`AssemblyResult.asset_contents` 实为 **assetId → bytes**，
    `_with_assembled_contents` 当前将其当路径与 base64 文本」——这两处都要修。
    """

    PNG = (b"\x89PNG\r\n\x1a\n" + b"C465-alias-fixture-bytes")

    def _project(self) -> dict:
        """两个 assetId 指向同一个 packagePath。"""
        from native_author import material_document as md
        from native_author import rules_document as rd
        from native_author import rules_assembly as ra
        import base64
        import hashlib

        project = ra.load_sample_project()
        digest = "sha256:" + hashlib.sha256(self.PNG).hexdigest()
        record = {"packagePath": "assets/pawn.png", "mediaType": "image/png",
                  "contentDigest": digest,
                  "dataBase64": base64.b64encode(self.PNG).decode("ascii")}
        declaration = {"packagePath": "assets/pawn.png",
                       "mediaType": "image/png", "contentDigest": digest}
        slot = project["materialImports"][0]
        slot["assets"] = [dict(declaration, assetId="pawn-a"),
                          dict(declaration, assetId="pawn-b")]
        slot["files"] = [dict(record)]
        slot["contentDigest"] = md.identity_of(
            rd._snapshot_as_package(slot, rd._read_geometry_version(project)))
        return project

    def test_two_asset_ids_share_one_file(self) -> None:
        """两条声明、一条文件（同路径只收一次）。"""
        from native_author import game_export as ge
        project = self._project()
        text, problems = ge.container_text(project)
        self.assertEqual(problems, [], "不该有诊断")
        body = json.loads(text)
        self.assertEqual(len(body["files"]), 1,
                         f"同路径只该有一条文件：{body['files']}")
        self.assertEqual(body["files"][0]["packagePath"], "assets/pawn.png")

    def test_round_trip_in_another_process_reads_same_bytes(self) -> None:
        """另进程读回：声明数、路径与实际字节一致。"""
        from native_author import game_export as ge
        project = self._project()
        text, problems = ge.container_text(project)
        self.assertEqual(problems, [])
        target = Path(tempfile.mkdtemp(prefix="c465rt_")) / "游戏包.json"
        try:
            target.write_text(text, encoding="utf-8")
            script = (
                "import base64, json, sys\n"
                "body = json.load(open(sys.argv[1], encoding='utf-8'))\n"
                "print(len(body['files']))\n"
                "print(body['files'][0]['packagePath'])\n"
                "print(base64.b64encode(b''.join(["
                "base64.b64decode(body['files'][0]['dataBase64'])"
                "])).decode('ascii'))\n")
            import subprocess
            done = subprocess.run(
                [sys.executable, "-B", "-c", script, str(target)],
                capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, 0, done.stderr)
            lines = done.stdout.strip().splitlines()
            self.assertEqual(lines[0], "1", "另进程应读到一条文件")
            self.assertEqual(lines[1], "assets/pawn.png")
            self.assertEqual(
                lines[2],
                __import__("base64").b64encode(self.PNG).decode("ascii"),
                "另进程读到的字节要与原字节一致")
        finally:
            shutil.rmtree(target.parent, ignore_errors=True)

    def test_same_content_different_paths_are_both_emitted(self) -> None:
        """相同内容、不同路径 → 两条文件分别输出（身份各自保留）。"""
        from native_author import material_document as md
        from native_author import rules_document as rd
        from native_author import rules_assembly as ra
        from native_author import game_export as ge
        import base64
        import hashlib

        project = ra.load_sample_project()
        digest = "sha256:" + hashlib.sha256(self.PNG).hexdigest()
        b64 = base64.b64encode(self.PNG).decode("ascii")
        slot = project["materialImports"][0]
        slot["assets"] = [
            {"assetId": "pawn-a", "packagePath": "assets/a.png",
             "mediaType": "image/png", "contentDigest": digest},
            {"assetId": "pawn-b", "packagePath": "assets/b.png",
             "mediaType": "image/png", "contentDigest": digest}]
        slot["files"] = [
            {"packagePath": "assets/a.png", "mediaType": "image/png",
             "contentDigest": digest, "dataBase64": b64},
            {"packagePath": "assets/b.png", "mediaType": "image/png",
             "contentDigest": digest, "dataBase64": b64}]
        slot["contentDigest"] = md.identity_of(
            rd._snapshot_as_package(slot, rd._read_geometry_version(project)))
        text, problems = ge.container_text(project)
        self.assertEqual(problems, [])
        body = json.loads(text)
        paths = sorted(one["packagePath"] for one in body["files"])
        self.assertEqual(paths, ["assets/a.png", "assets/b.png"],
                         "相同内容的不同路径要分别输出")

    def test_asset_contents_are_keyed_by_asset_id(self) -> None:
        """`_with_assembled_contents` 要按 **assetId → bytes** 解析，不是路径→base64。"""
        from native_author import game_export as ge
        project = self._project()
        contents = {"pawn-a": self.PNG}          # assetId → bytes
        exportable = ge._with_assembled_contents(project, contents)
        files = exportable["materialImports"][0]["files"]
        self.assertTrue(files, "应按 assetId 找到声明并产出文件记录")
        entry = files[-1]
        self.assertEqual(entry["packagePath"], "assets/pawn.png",
                         "路径要取声明的 packagePath，而不是 assetId")
        self.assertEqual(entry["mediaType"], "image/png")
        self.assertTrue(entry["contentDigest"].startswith("sha256:"))
        import base64
        self.assertEqual(base64.b64decode(entry["dataBase64"]), self.PNG,
                         "bytes 要编码成 base64 文本")


class C466SourcePathTests(unittest.TestCase):
    """C466 `QA-M032-SOURCEPATH01-v1`：导出目标不能是**当前作者工程本身**。

    缺口在 `RulesWindow.export_game_dialog`：选中路径后直接调 `ge.export_game`，
    没有像同窗「保存 / 另存为」那样先做 `_same_file` 同源判定。
    同源时必须拒绝并保留源字节、草稿与校验状态；另选路径仍能正常导出。
    """

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="c466src_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def _window(self):
        from PySide6.QtWidgets import QApplication
        self.application = QApplication.instance() or QApplication([])
        from native_author import rules_assembly as ra
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        window.applied = ra.load_sample_project()
        self.assertTrue(window.run_full_preflight(),
                        window.status_label.text())
        self.assertTrue(window.export_game_button.isEnabled())
        return window

    def _with_save_path(self, target: Path):
        import native_author.rules_window as module
        original = module.QFileDialog.getSaveFileName
        module.QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (str(target), ""))
        return original, module

    def test_export_to_open_project_is_refused(self) -> None:
        """目标 = 当前打开的作者工程 → 拒绝，源字节与草稿都保留。"""
        window = self._window()
        source = self.directory / "作者工程.json"
        source.write_text(json.dumps(window.applied, ensure_ascii=False),
                          encoding="utf-8")
        window.path = source
        before = source.read_bytes()
        original, module = self._with_save_path(source)
        try:
            accepted = window.export_game_dialog()
        finally:
            module.QFileDialog.getSaveFileName = original
        self.assertFalse(accepted, "同源导出必须被拒绝")
        self.assertEqual(source.read_bytes(), before, "源字节不许被改写")
        self.assertIsNotNone(window.applied, "草稿必须保留")
        self.assertIsNotNone(getattr(window, "_checked_export", None),
                             "校验状态必须保留")
        self.assertIn("作者工程", window.status_label.text())
        self.application.processEvents()

    def test_export_to_other_path_still_works(self) -> None:
        """另选不同路径 → 正常导出。"""
        window = self._window()
        source = self.directory / "作者工程.json"
        source.write_text(json.dumps(window.applied, ensure_ascii=False),
                          encoding="utf-8")
        window.path = source
        before = source.read_bytes()
        target = self.directory / "导出包.json"
        original, module = self._with_save_path(target)
        try:
            accepted = window.export_game_dialog()
        finally:
            module.QFileDialog.getSaveFileName = original
        self.assertTrue(accepted, window.status_label.text())
        self.assertTrue(target.exists(), "另路径应真的写出文件")
        self.assertEqual(source.read_bytes(), before, "作者工程不许被改写")
        self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
