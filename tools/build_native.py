"""M037 Windows 构建入口 —— 生成发行目录。

行文：「拟构建入口 `build(manifest,output_dir)` → 发行目录、依赖版本与失败阶段；
清单包含 Qt、冻结 schema、Python 内核和随产品文件。首次构建仅使用已批准可用的依赖及工具。」
「清单留发行根目录中 Node、Python、网页静态文件、冻结目录和生产样例的位置，
M038 以 M009a 锁定版本按同一清单生成首个可试玩发行物。」

本模块只做**构建规划与复制**：把清单里的各部分复制到 output_dir，并回报
实际读到的版本与失败阶段。**不**打包、**不**改仓库内既有文件。

清单结构（纯数据，可序列化成 JSON）：

```json
{
  "name": "cardgame-native",
  "schemaVersion": "0.2.9",
  "entries": [
    {"id": "kernel", "kind": "tree", "source": "python/native_author",
     "target": "native_author"},
    {"id": "schema", "kind": "tree",
     "source": "packages/contracts/schema", "target": "contracts/schema"},
    {"id": "samples", "kind": "files", "target": "examples",
     "sources": ["python/native/examples/playable-0.2.9.json"]},
    {"id": "web", "kind": "files", "target": "web",
     "sources": ["tools/serve_editor.mjs"]}
  ]
}
```

Qt 与 Python 解释器属**外部依赖**：清单用 `requires` 记录要求，
构建时只核对是否满足并回读实际版本，不复制解释器（那属 M038 的发行封装）。
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

STAGES = ("validate", "prepare", "copy", "verify", "done")


class BuildResult:
    """构建结果：发行目录、依赖版本、失败阶段或诊断。"""

    def __init__(self, ok: bool, output_dir: Path | None = None,
                 stage: str = "done", versions: dict | None = None,
                 diagnostics: list[str] | None = None,
                 copied: int = 0) -> None:
        self.ok = ok
        self.output_dir = output_dir
        self.stage = stage
        self.versions = versions or {}
        self.diagnostics = diagnostics or []
        self.copied = copied

    def __repr__(self) -> str:                    # pragma: no cover - 调试用
        return (f"BuildResult(ok={self.ok}, stage={self.stage}, "
                f"copied={self.copied}, dir={self.output_dir})")


def default_manifest(root: Path | None = None) -> dict:
    """随仓库的默认构建清单（M037：留 Node/Python/网页/冻结目录/样例的位置）。"""
    base = root or Path(__file__).resolve().parents[1]
    return {
        "name": "cardgame-native",
        "schemaVersion": "0.2.9",
        "requires": {"python": "3.13", "qt": "6.9", "node": "22"},
        "entries": [
            # 内核放在 `python/native_author/`：它内部用
            # `Path(__file__).resolve().parents[2] / "packages/contracts/schema"`
            # 找冻结契约，必须让 `parents[2]` 正好落在**发行根**，
            # 否则运行时找不到 schema（C382/C384 M037「运行时解析自己的导入」）。
            {"id": "kernel", "kind": "tree",
             "source": "python/native_author", "target": "python/native_author",
             "exclude": ["__pycache__", "*.pyc"]},
            {"id": "author-agent", "kind": "tree",
             "source": "python/author_agent", "target": "python/author_agent",
             "exclude": ["__pycache__", "*.pyc"]},
            # C382/C384 M037：内核在写盘/装配/编译路径上 import `rules_v1`
            # 与 `tools.compile_run_driver`，发行目录必须带上这两棵。
            {"id": "rules", "kind": "tree",
             "source": "python/rules_v1", "target": "python/rules_v1",
             "exclude": ["__pycache__", "*.pyc"]},
            {"id": "tools", "kind": "tree",
             "source": "tools", "target": "tools",
             "exclude": ["__pycache__", "*.pyc", "build_native.py"]},
            # 冻结 schema 落在读方算出来的位置：发行根 + packages/contracts/schema
            {"id": "schema", "kind": "tree",
             "source": "packages/contracts/schema",
             "target": "packages/contracts/schema",
             "exclude": ["__pycache__", "*.pyc"]},
            {"id": "samples", "kind": "files", "target": "examples",
             "sources": ["python/native/examples/playable-0.2.9.json",
                         "python/native/examples/playable-material-0.2.9.json"]},
            # C392/C415 `QA-M037-WEB-MANIFEST01`：**不再**把 `serve_editor.mjs` 单独
            # 复制成 `web/` 同名副本——它 `import "./compile_bridge.mjs"`、
            # `"../packages/project-model/src/..."`，那份副本无法独立运行。
            # 正式入口就是 `tools/serve_editor.mjs`（上面的 tools 树已带上），
            # 并按脚本 `ROOT = fileURLToPath(new URL("..", import.meta.url))`
            # 真实引用的相对位置补齐它要读的页面与模块。
            # `node_modules` **保留**：C392 要求「使用仓库已锁定的依赖」，
            # `validate.ts` 运行时要 `ajv`（在 `packages/project-model/node_modules`），
            # `serve_editor.mjs` 要根部的 `typescript`。
            {"id": "project-model", "kind": "tree",
             "source": "packages/project-model", "target": "packages/project-model",
             "exclude": ["__pycache__", "*.pyc", "*.test.ts", "*.spec.ts"]},
            {"id": "editor", "kind": "tree",
             "source": "packages/editor", "target": "packages/editor",
             "exclude": ["__pycache__", "*.pyc", "*.test.ts", "*.spec.ts"]},
            # 根部的 `typescript`（`serve_editor.mjs` 直接 `import ts from "typescript"`）
            {"id": "node-runtime", "kind": "tree",
             "source": "node_modules/typescript",
             "target": "node_modules/typescript"},
        ],
        "_root": str(base),
    }


def read_versions(node: str = "node") -> dict:
    """读实际可用的依赖版本（读不到就如实写 None，不猜）。"""
    found: dict[str, Any] = {
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    try:
        import PySide6
        found["qt"] = getattr(PySide6, "__version__", None)
    except Exception:                              # noqa: BLE001 - 缺 Qt 属可报状态
        found["qt"] = None
    try:
        out = subprocess.run([node, "--version"], capture_output=True,
                             text=True, timeout=20)
        found["node"] = out.stdout.strip() or None
    except Exception:                              # noqa: BLE001
        found["node"] = None
    return found


def _major(text: Any) -> str | None:
    """取出主版本号：`v22.13.1` / `6.9.3` / `3.13.9` 都给 `22`/`6`/`3`。

    不能直接 `startswith`——node 打版本带 `v` 前缀，`v22.13.1` 不以 `22` 开头。
    """
    if text is None:
        return None
    cleaned = str(text).strip().lstrip("vV")
    head = cleaned.split(".")[0]
    return head if head.isdigit() else None


def _check_requires(requires: Mapping[str, Any], versions: Mapping[str, Any],
                    problems: list[str]) -> None:
    """只核**主版本**是否满足，不做精确版本匹配（清单写的是系列）。"""
    for name, wanted in requires.items():
        actual = versions.get(name)
        if actual is None:
            problems.append(f"缺少依赖 {name}（清单要求 {wanted}）")
            continue
        got_major = _major(actual)
        want_major = _major(wanted)
        if got_major is None:
            problems.append(
                f"依赖 {name} 的版本无法解析：{actual!r}")
            continue
        if want_major is not None and got_major != want_major:
            problems.append(
                f"依赖 {name} 版本不符：要求 {wanted}，实际 {actual}")


def _entry_sources(root: Path, entry: Mapping[str, Any]) -> list[Path]:
    if entry.get("kind") == "tree":
        return [root / str(entry["source"])]
    return [root / str(one) for one in entry.get("sources") or []]


def _target_problem(target: str) -> str:
    """`target` 必须落在发行根内（C382/C384 M037：绝对盘符、UNC 与 `..` 都要拒）。

    只看字符串即可判定，不需要真实路径；这样在**任何**平台上都能拦住
    `C:\\Windows`、`\\\\server\\share`、`/etc` 与 `a/../../b` 这类目标。
    """
    text = target.strip()
    if not text:
        return "不能是空字符串"
    if text.startswith("\\\\") or text.startswith("//"):
        return "不能是 UNC 路径"
    if text.startswith("/") or text.startswith("\\"):
        return "不能是根路径"
    if len(text) >= 2 and text[1] == ":":
        return "不能带盘符（必须是相对发行根的路径）"
    parts = Path(text.replace("\\", "/")).parts
    if ".." in parts:
        return "不能包含 ..（会逃出发行根）"
    return ""


def validate_manifest(manifest: Mapping[str, Any],
                      root: Path | None = None) -> list[str]:
    """构建前的静态核对：清单结构 + 每个来源存在。"""
    problems: list[str] = []
    if not isinstance(manifest, Mapping):
        return ["清单必须是对象"]
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        return ["清单没有 entries"]
    base = Path(manifest.get("_root") or root or Path.cwd())
    ids: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"$.entries[{index}]"
        if not isinstance(entry, Mapping):
            problems.append(f"{where} 必须是对象")
            continue
        name = entry.get("id")
        if not isinstance(name, str) or not name:
            problems.append(f"{where}.id 必填")
        elif name in ids:
            problems.append(f"{where}.id 重复：{name}")
        else:
            ids.add(name)
        if entry.get("kind") not in ("tree", "files"):
            problems.append(f"{where}.kind 必须是 tree 或 files")
        target = entry.get("target")
        if not isinstance(target, str) or not target:
            problems.append(f"{where}.target 必填")
        else:
            problem = _target_problem(target)
            if problem:
                problems.append(f"{where}.target {problem}")
        for source in _entry_sources(base, entry):
            if not source.exists():
                problems.append(f"{where} 的来源不存在：{source}")
    return problems


def _copy_tree(source: Path, target: Path, excludes: list[str]) -> int:
    count = 0
    target.mkdir(parents=True, exist_ok=True)
    for item in source.rglob("*"):
        if item.is_dir():
            continue
        relative = item.relative_to(source)
        parts = set(relative.parts)
        if parts & {one for one in excludes if "*" not in one}:
            continue
        if any(relative.match(one) for one in excludes if "*" in one):
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
        count += 1
    return count


LAUNCHER_PY = '''"""从发行根定位作者应用及其随包运行库。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def prepare() -> None:
    for candidate in (ROOT / "python", ROOT):
        text = str(candidate)
        if candidate.is_dir() and text not in sys.path:
            sys.path.insert(0, text)

    # 原生窗启动网页服务时沿用本进程的 Python 和 Node 查找路径。
    os.environ["CARDGAME_PYTHON"] = sys.executable
    runtime = ROOT / "runtime"
    if (runtime / "node.exe").is_file():
        path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(runtime) + (os.pathsep + path if path else "")


def main(argv: list[str] | None = None) -> int:
    prepare()
    from native_author.app import main as open_author
    return open_author(argv)


if __name__ == "__main__":
    raise SystemExit(main())
'''


LAUNCHER_CMD = """@echo off
rem M037：发行目录的 Windows 双击入口。
rem 按**本文件所在目录**定位发行根，不依赖当前工作目录（中文路径也要能用）。
setlocal
set "RELEASE_ROOT=%~dp0"
set "PYTHON_EXE=%~dp0runtime\\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"
"%PYTHON_EXE%" -X utf8 -B "%~dp0launcher.py" %*
endlocal
"""


SERVE_PY = '''"""发行目录的本机服务宿主（M038）。

**服务子进程用发行内 Python 起**：本脚本由发行根的双击入口启动，
`sys.executable` 就是发行自带的解释器，传给 node 的 `CARDGAME_PYTHON`
就是它（node 侧的编译/校验桥据此调 Python）；node 静态服务由它拉起，
关窗或 Ctrl+C 时只回收**本实例**的子进程并 wait，不留孤儿。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 实际清单路径（旧示例写的是 `web/serve_editor.mjs`，那个副本 C415 已移除）
SERVER = ROOT / "tools" / "serve_editor.mjs"

EDITOR_LINE = "editor page:"


def find_node() -> str | None:
    """优先用发行内 node，其次退回 PATH 上的 node。"""
    bundled = ROOT / "runtime" / "node.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("node")


def pick_port() -> int:
    """选一个**非零回环端口**（同 sandbox_bridge：先请内核给空闲端口）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def read_editor_url(process, timeout: float = 45.0,
                    keep: list[str] | None = None) -> str | None:
    """从**自己的 node 子进程 stdout** 里读 `editor page: <url>`。

    C421 `QA-M038-SERVICE01-v2`：原来只 `wait_ready(url)` 看回环地址是不是返回 200，
    但那个端口可能已经被**别人的服务**占了（`pick_port()` 选完到 node 绑上之间有窗口），
    于是会把无关服务当成自己的编辑器打开。真相只能来自**本进程**的输出。

    C443 `QA-M038-SERVICE01-v3`：读到的**其他行**要暂存进 `keep`（有界），
    不能直接丢弃——子进程早退时那几行里往往就有真正的错误原因，
    而 `communicate` 只能读到**剩余**输出，已经读走的部分就再也拿不回来了。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = process.stdout.readline() if process.stdout else ""
        if not line:
            # 没有新行：看看子进程是不是已经死了
            if process.poll() is not None:
                return None
            time.sleep(0.05)
            continue
        stripped = line.strip()
        if stripped.startswith(EDITOR_LINE):
            return stripped[len(EDITOR_LINE):].strip() or None
        # 非就绪行：保留近期文本（有界，避免长输出吃内存）
        if keep is not None and stripped:
            keep.append(stripped)
            if len(keep) > 40:
                del keep[:-40]
    return None


def wait_ready(url: str, timeout: float = 45.0, process=None) -> bool:
    """**实际回环地址可达**之后才开浏览器（不看日志猜）。

    传了 `process` 时，子进程一旦退出就立刻失败——不去请求别人的服务。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        try:
            with opener.open(url, timeout=1) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def main() -> int:
    if not SERVER.exists():
        print(f"发行目录缺少网页服务入口：{SERVER}", file=sys.stderr)
        return 2
    node = find_node()
    if node is None:
        print("找不到 node：发行目录没有 runtime/node.exe，PATH 上也没有",
              file=sys.stderr)
        return 2
    port = pick_port()
    url = f"http://127.0.0.1:{port}/"
    # 环境**副本**：`CARDGAME_PYTHON` 指向本进程的解释器（发行内 Python）
    env = dict(os.environ)
    env["CARDGAME_PYTHON"] = sys.executable
    process = subprocess.Popen(
        [node, "--experimental-strip-types", str(SERVER), str(port)],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace")
    reclaimed = False
    try:
        # C421 `QA-M038-SERVICE01-v2`：**先**从自己的 node stdout 确认页面与地址，
        # 再检查子进程还活着，最后才请求页面并开浏览器。
        # C443：读就绪标记时把其他行暂存下来，早退时一起回传（错误不再被吞）。
        seen: list[str] = []
        reported = read_editor_url(process, keep=seen)
        alive = process.poll() is None
        if reported is None or not alive:
            # 早退：输出子进程错误、非零返回，**不打开任何其他服务**
            print("网页服务没能起来"
                  + ("（子进程已退出）" if not alive else "（没读到页面地址）"),
                  file=sys.stderr)
            if reported:
                print(f"子进程报告的地址：{reported}", file=sys.stderr)
            # 先补上读就绪标记时已经消费掉的行（真正的错误往往在这里）
            if seen:
                # 用 chr(10) 拼行：本模板是普通三引号字符串，写反斜杠 n 这类
                # 转义会在生成时被解释成真换行，把语句拆断（C443 实测踩到）。
                print(chr(10).join(seen[-40:]), file=sys.stderr)
            output = ""
            try:
                if process.poll() is None:
                    process.terminate()
                output = process.communicate(timeout=5)[0] or ""
            except subprocess.TimeoutExpired:
                process.kill()
            reclaimed = True
            if output.strip():
                print(output.strip()[-2000:], file=sys.stderr)
            return 1
        url = reported
        if not wait_ready(url, process=process):
            # 启动失败：保留错误与非零退出码，不另开别的服务
            print(f"网页服务没有在 {url} 就绪", file=sys.stderr)
            output = ""
            try:
                process.terminate()
                output = process.communicate(timeout=5)[0] or ""
            except subprocess.TimeoutExpired:
                process.kill()
            reclaimed = True
            if output.strip():
                print(output.strip()[-2000:], file=sys.stderr)
            return 1
        print(f"{EDITOR_LINE} {url}", flush=True)
        webbrowser.open(url)
        try:
            process.wait()
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        # **只回收本实例的子进程**并 wait，不留孤儿
        if not reclaimed and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
'''


def write_launcher(target_root: Path) -> list[str]:
    """在发行根写出可双击入口与自定位的 Python 入口脚本（M037/M038）。
    返回诊断（空列表表示成功）。只写这些文件，不动已复制的内容。
    """
    problems: list[str] = []
    for name, text, newline in (
            ("launcher.py", LAUNCHER_PY, None),
            ("试玩双人比大小.cmd", LAUNCHER_CMD.replace("%*", "--demo"), "\r\n"),
            ("打开物料窗.cmd", LAUNCHER_CMD, "\r\n"),
            ("打开规则编辑器.cmd", LAUNCHER_CMD.replace("%*", "--rules %*"), "\r\n"),
            ("serve.py", SERVE_PY, None)):
        try:
            (target_root / name).write_text(text, encoding="utf-8",
                                            newline=newline)
        except OSError as error:
            problems.append(f"无法写出 {name}：{error}")
    return problems


def write_release_record(target_root: Path, versions: Mapping[str, Any],
                         manifest: Mapping[str, Any]) -> list[str]:
    """写 `release.json`：发行**身份**、**版本**与**发行内路径**（M038）。

    这是"M038 按同一清单复用"和"记录发行身份及版本"的落点：
    干净机上只读这个文件就能知道这套发行是什么、依赖哪个解释器/运行库。
    """
    record = {
        "name": manifest.get("name"),
        "schemaVersion": manifest.get("schemaVersion"),
        "identity": f"{manifest.get('name')}@{manifest.get('schemaVersion')}",
        "versions": dict(versions or {}),
        "requires": dict(manifest.get("requires") or {}),
        # **发行内路径**：相对发行根，不写绝对路径（发行目录会被移动）
        "paths": {
            "python": "runtime/python.exe",
            "pythonFallback": "python",
            "node": "runtime/node.exe",
            "nodeFallback": "node",
            "qt": "runtime/PySide6",
            "qtFallback": "site-packages/PySide6",
            "entry": "launcher.py",
            "entryCmd": "打开物料窗.cmd",
            "demoCmd": "试玩双人比大小.cmd",
            "serviceEntry": "serve.py",
            "rulesCmd": "打开规则编辑器.cmd",
            "webServer": "tools/serve_editor.mjs",
            "samples": "examples",
        },
        "notes": [
            "服务子进程用发行内 Python 起（serve.py 里的 sys.executable），"
            "不依赖机器上全局安装的 python。",
            "发行目录可移动；所有路径都相对发行根，不含绝对路径。",
        ],
    }
    try:
        (target_root / "release.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except OSError as error:
        return [f"无法写出 release.json：{error}"]
    return []


def build(manifest: Mapping[str, Any], output_dir: str | Path,
          *, root: Path | None = None, node: str = "node",
          versions: Mapping[str, Any] | None = None) -> BuildResult:
    """按清单把各部分复制到 `output_dir`，回报阶段与版本。

    失败一律给**具体阶段**（validate/prepare/copy/verify），
    不会留下"看起来成功"的半成品标记：`done` 只在 verify 之后写。
    """
    base = Path(manifest.get("_root") or root or Path.cwd()) \
        if isinstance(manifest, Mapping) else Path.cwd()
    # ① validate
    problems = validate_manifest(manifest, root=base)
    if problems:
        return BuildResult(False, stage="validate", diagnostics=problems[:8])
    actual = dict(versions) if versions is not None else read_versions(node)
    requires = manifest.get("requires") or {}
    problems = []
    _check_requires(requires, actual, problems)
    if problems:
        return BuildResult(False, stage="validate", versions=actual,
                           diagnostics=problems[:8])
    # ② prepare：**已有非空输出目录一律拒绝**（C382/C384 M037 写盘边界）。
    # v1 在 validate/copy 之前就 `rmtree(target_root)`，等于把作者已有的发行目录
    # 先删掉；一旦后续阶段失败，文件就没了。现在只剩"不存在"或"空目录"两种可写状态。
    target_root = Path(output_dir)
    try:
        if target_root.exists():
            if not target_root.is_dir():
                return BuildResult(False, stage="prepare", versions=actual,
                                   diagnostics=[f"输出路径不是目录：{target_root}"])
            try:
                existing = list(target_root.iterdir())
            except OSError as error:
                return BuildResult(False, stage="prepare", versions=actual,
                                   diagnostics=[f"无法读取输出目录：{error}"])
            if existing:
                return BuildResult(
                    False, stage="prepare", versions=actual,
                    diagnostics=[
                        f"输出目录不是空的（已有 {len(existing)} 项）：{target_root}；"
                        f"为免覆盖已发出的文件，请换一个空目录或先自行清理"])
        target_root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return BuildResult(False, stage="prepare", versions=actual,
                           diagnostics=[f"无法准备输出目录：{error}"])
    # ③ copy
    copied = 0
    try:
        for entry in manifest["entries"]:
            destination = target_root / str(entry["target"])
            kind = entry["kind"]
            if kind == "tree":
                source = base / str(entry["source"])
                copied += _copy_tree(source, destination,
                                     list(entry.get("exclude") or []))
            else:
                destination.mkdir(parents=True, exist_ok=True)
                for one in entry.get("sources") or []:
                    source = base / str(one)
                    shutil.copy2(source, destination / source.name)
                    copied += 1
    except OSError as error:
        return BuildResult(False, stage="copy", versions=actual, copied=copied,
                           diagnostics=[f"复制失败：{error}"])
    # ④ verify：每个 target 都在，且有内容
    problems = []
    for entry in manifest["entries"]:
        destination = target_root / str(entry["target"])
        if not destination.exists():
            problems.append(f"发行目录缺少 {entry['target']}")
        elif destination.is_dir() and not any(destination.iterdir()):
            problems.append(f"发行目录里 {entry['target']} 是空的")
    if problems:
        return BuildResult(False, stage="verify", versions=actual,
                           copied=copied, diagnostics=problems[:8])
    # ⑤ 启动器：可双击入口 + 自定位的 Python 入口（M037）
    problems = write_launcher(target_root)
    if problems:
        return BuildResult(False, stage="verify", versions=actual,
                           copied=copied, diagnostics=problems[:8])
    # ⑥ done：写清单副本，供 M038 按同一清单复用
    stamp = target_root / "build-manifest.json"
    try:
        payload = {key: value for key, value in manifest.items()
                   if not key.startswith("_")}
        payload["versions"] = dict(actual)
        stamp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    except OSError as error:
        return BuildResult(False, stage="verify", versions=actual,
                           copied=copied,
                           diagnostics=[f"无法写出构建清单：{error}"])
    # ⑦ M038：记录发行身份、版本与发行内路径
    problems = write_release_record(target_root, actual, manifest)
    if problems:
        return BuildResult(False, stage="verify", versions=actual,
                           copied=copied, diagnostics=problems[:8])
    return BuildResult(True, output_dir=target_root, stage="done",
                       versions=actual, copied=copied)


def _main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    output = args[0] if args else "dist-native"
    result = build(default_manifest(), output)
    print(json.dumps({
        "ok": result.ok, "stage": result.stage,
        "output": str(result.output_dir) if result.output_dir else None,
        "copied": result.copied, "versions": result.versions,
        "diagnostics": result.diagnostics}, ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
