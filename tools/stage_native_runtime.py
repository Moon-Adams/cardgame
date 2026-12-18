"""M038 独立运行库准备（M038-RUNTIME-C420）。

C420：**发行网页服务启动失败**（`QA-M038-SERVICE01`），运行库封装未验，M038 不签收。
本模块只做一件事：把发行需要的**运行库来源定位出来、按需搬进 `runtime/`、
并把缺什么说清楚**——不猜、不静默跳过。

契约依据（都来自本仓库既有事实，不是新约定）：

- `tools/build_native.py` 的 `release.json` 已经把发行内路径定死：
  `python=runtime/python.exe`、`node=runtime/node.exe`、`qt=runtime/PySide6`；
- `serve.py` 优先用 `runtime/node.exe` 起服务，宿主用 `sys.executable`；
- 发行根因此需要 `runtime/` 真的有这些件，否则"网页服务启动失败"。

**定位口径**（逐个具名，缺哪件报哪件）：

| 件 | 首选来源 | 备用 |
| --- | --- | --- |
| Python | 运行本模块的解释器所在环境（`sys.prefix`） | `sys.executable` |
| Qt | `PySide6` 包目录 | `site-packages/PySide6` |
| Node | `runtime/node.exe`（已备） | PATH 上的 `node` |

只做暂存与核对：不下载、不改系统 PATH、不动发行目录以外的东西。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "RUNTIME_DIR",
    "find_node",
    "find_python",
    "find_qt",
    "locate_runtime",
    "stage_runtime",
]

RUNTIME_DIR = "runtime"

# 具名诊断码
MISSING_PYTHON = "RUNTIME-001"
MISSING_QT = "RUNTIME-002"
MISSING_NODE = "RUNTIME-003"
TARGET_NOT_DIR = "RUNTIME-004"


def _first_file(candidates) -> Path | None:
    for one in candidates:
        if one is None:
            continue
        path = Path(one)
        if path.is_file():
            return path
    return None


def _first_dir(candidates) -> Path | None:
    for one in candidates:
        if one is None:
            continue
        path = Path(one)
        if path.is_dir():
            return path
    return None


def find_python(prefix: Path | str | None = None) -> Path | None:
    """定位可搬进发行内的**解释器**。

    C421 `QA-M038-RUNTIME01`：**显式给 `prefix` 时只在这个来源里找**，
    不回退到 `sys.executable`、也不借本机 PATH 补件——否则"来源里没有"
    会被本机有掩盖成"找到了"，发到没装 Python 的机器上就起不来。
    只有 `prefix is None`（问"本机有什么"）才退回当前解释器。
    """
    base = Path(prefix) if prefix is not None else Path(sys.prefix)
    candidates = [
        base / "Scripts" / "python.exe",
        base / "bin" / "python3",
        base / "bin" / "python",
        # C443：获准的可移位布局也允许**根层** `python.exe`
        base / "python.exe",
        base / "python",
    ]
    found = _first_file(candidates)
    if found is not None:
        return found
    if prefix is not None:
        return None
    return Path(sys.executable) if sys.executable else None


def looks_like_venv_launcher(python: Path) -> bool:
    """这个 `python.exe` 是不是**只会在 venv 里跑**的启动器？

    C421：真实 venv 的 `python.exe` 是个薄启动器，靠同目录的 `pyvenv.cfg`
    找到真正的解释器与标准库。把它单独复制到发行目录，运行时会
    `failed to locate pyvenv.cfg` 并以 106 退出——必须在复制前就认出来。
    """
    parent = python.parent
    for candidate in (parent / "pyvenv.cfg", parent.parent / "pyvenv.cfg"):
        if candidate.exists():
            return True
    return False


def find_qt(prefix: Path | str | None = None) -> Path | None:
    """定位 `PySide6` 包目录（Qt 运行库随它一起走）。

    **显式给 `prefix` 时不回退到本机已装的 PySide6**：发行必须自带运行库，
    回退会把"这个前缀里没有 Qt"掩盖成本机有——那正是服务起不来的根因之一。
    只有 `prefix is None`（问"本机有什么"）才退回导入路径。
    """
    base = Path(prefix) if prefix is not None else Path(sys.prefix)
    candidates = [base / "Lib" / "site-packages" / "PySide6",
                  base / "lib" / "site-packages" / "PySide6",
                  # C443：获准的可移位布局也允许**根层** `PySide6`
                  base / "PySide6"]
    found = _first_dir(candidates)
    if found is not None:
        return found
    if prefix is not None:
        return None
    try:
        import PySide6  # noqa: F401 - 只为拿路径
        return Path(PySide6.__file__).parent
    except Exception:                # noqa: BLE001 - 缺 Qt 是正常情形
        return None


def find_node(prefix: Path | str | None = None,
              *, strict: bool = False) -> Path | None:
    """定位 node：先看发行根已备的 `runtime/node.exe`，再退回 PATH。

    C443 `QA-M038-RUNTIME01-v2`：**显式来源**（`strict=True`）时**不许**从 PATH 借——
    那会把"这个来源里没有 Node"掩盖成本机有，装到没装 Node 的机器上就起不来。
    显式来源里也接受根层 `node.exe`（获准的可移位布局之一）。
    """
    base = Path(prefix) if prefix is not None else Path.cwd()
    bundled = _first_file([base / RUNTIME_DIR / "node.exe",
                           base / RUNTIME_DIR / "node",
                           base / "node.exe", base / "node"])
    if bundled is not None:
        return bundled
    if strict or prefix is not None:
        return None
    from_path = shutil.which("node")
    return Path(from_path) if from_path else None


def locate_runtime(prefix: Path | str | None = None,
                   target_root: Path | str | None = None) -> dict:
    """把三件的位置与缺失情况一次说清（**不改任何文件**）。"""
    base = Path(prefix) if prefix is not None else Path(sys.prefix)
    root = Path(target_root) if target_root is not None else Path.cwd()
    python = find_python(base)
    qt = find_qt(base)
    # C443：显式来源时三件都从**该来源**解析（含根层 node.exe），不借 PATH、不借目标根
    node = find_node(base if prefix is not None else root,
                     strict=prefix is not None)
    problems: list[dict] = []
    if python is None:
        problems.append({
            "code": MISSING_PYTHON, "path": "runtime/python.exe",
            "message": f"找不到可打包的 Python 解释器（在 {base} 下看了 "
                       f"Scripts/python.exe 与 bin/python3）；"
                       f"发行根需要 runtime/python.exe 才能独立启动"})
    if qt is None:
        problems.append({
            "code": MISSING_QT, "path": "runtime/PySide6",
            "message": "找不到 Qt 运行库（PySide6 包目录）；"
                       "发行根需要 runtime/PySide6 才能开窗口"})
    if node is None:
        problems.append({
            "code": MISSING_NODE, "path": "runtime/node.exe",
            "message": "找不到 node（发行根没有 runtime/node.exe，PATH 上也没有）；"
                       "网页编辑器服务起不来"})
    return {
        "ok": not problems,
        "python": str(python) if python else None,
        "qt": str(qt) if qt else None,
        "node": str(node) if node else None,
        "problems": problems,
    }


def _copy_python(source: Path, target: Path) -> None:
    """把解释器所在目录**按实际布局**搬到 `target/python.exe`。

    C421 `QA-M038-RUNTIME01`：只搬 **venv 启动器**（旁边有 `pyvenv.cfg`）会伪成功，必须拒绝。

    C450 `QA-M038-RUNTIME01-v3`：原来按**固定名单**（`Lib`/`DLLs`/三个 dll）复制，
    可移位解释器常见的同层依赖（`shiboken6`、`jsonschema`、`python313.zip`、
    `python313._pth`）因此全部缺失。改成按来源**实际布局**复制、相对路径不变。

    C452 `QA-M038-RUNTIME01-v4`：输出目录嵌在来源**子目录**里时（例如来源含
    `release/runtime` 且它正是暂存目标），只在顶层跳过目标不够——`release/` 是目标的
    **祖先**会被放行，递归进去后就把输出复制到自身之下。修法：遍历前先解析出**实际暂存目录**，
    作为**排除路径**传给递归函数，并在**每一层调用之前**判断是不是输出根或其后代，命中就跳过；
    同一个父目录里**其他**正常文件照常保留。
    """
    if looks_like_venv_launcher(source):
        raise OSError(
            f"{source} 是虚拟环境启动器（旁边有 pyvenv.cfg），"
            f"单独复制到发行目录后无法定位标准库；"
            f"需要给出已获准的**完整可移位运行目录**")
    root = source.parent
    if (root / "conda-meta").is_dir() or (root.parent / "conda-meta").is_dir():
        raise OSError(f"{root} 属于完整 Conda 环境；请先准备单独的可移位运行目录")
    target.mkdir(parents=True, exist_ok=True)
    exclude = target.resolve()
    for entry in sorted(root.iterdir()):
        if _is_relative_to(entry, exclude):
            continue                 # 输出根本身：不当作输入
        _copy_entry(entry, target / entry.name, exclude=exclude)


def _is_relative_to(path: Path, base: Path) -> bool:
    """`path` 是否在 `base` 之内（含相等，不要求存在）。"""
    try:
        path.resolve().relative_to(Path(base).resolve())
        return True
    except (ValueError, OSError):
        return False


def _copy_entry(source: Path, target: Path,
                *, exclude: Path | None = None) -> None:
    """按**同一相对路径**复制一项；目标已存在则**逐字节保留**，只补缺失项。

    目录是**合并**而不是整体跳过：目标里已有 `Lib/` 时，里面缺的文件仍要补。

    `exclude` 是**输出根**（C452）。排除在**递归调用之前**判断，所以嵌在来源深处的
    暂存目录不会被送进来复制；同一父目录里的其他文件不受影响。
    `exclude` 缺省时行为与 v3 相同，既有调用不受影响。
    """
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for child in sorted(source.iterdir()):
            if exclude is not None and _is_relative_to(child, exclude):
                continue             # 输出根及其后代：不送进复制
            _copy_entry(child, target / child.name, exclude=exclude)
        return
    if target.exists():
        return                       # 已有目标：保留原文，不覆盖不删除
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def verify_staged_python(target: Path, *, timeout: float = 180.0) -> list[dict]:
    """**实际启动**暂存后的解释器并导入依赖，失败给具名问题。

    C421：只有这一步真的跑通，才能报告复制成功。检查项与
    `requirements-native-author.txt` / `requirements-dev.txt` 的实际依赖一致。
    """
    import subprocess
    interpreter = target / "python.exe"
    if not interpreter.exists():
        return [{"code": "RUNTIME-006", "path": str(interpreter),
                 "message": f"暂存目录里没有解释器：{interpreter}"}]
    probe = ("import sys\n"
             "import sqlite3, ssl\n"
             "import PySide6.QtCore, PySide6.QtGui, PySide6.QtWidgets\n"
             "import shiboken6\n"
             "import jsonschema\n"
             "print('OK', sys.version_info[:2], PySide6.QtCore.qVersion(),\n"
             "      shiboken6.__version__, jsonschema.__version__)\n")
    try:
        done = subprocess.run([str(interpreter), "-I", "-B", "-c", probe],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return [{"code": "RUNTIME-007", "path": str(interpreter),
                 "message": f"暂存后的解释器起不来：{error}"}]
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()[-800:]
        return [{"code": "RUNTIME-007", "path": str(interpreter),
                 "message": f"暂存后的解释器导入依赖失败（退出 {done.returncode}）："
                            f"{detail}"}]
    return []


def verify_staged_node(target: Path, *, timeout: float = 60.0) -> list[dict]:
    """**实际运行**暂存后的随包 Node，失败给具名问题。

    C443 `QA-M038-RUNTIME01-v2`：源码里原来只有 `verify_staged_python`，
    **没有执行暂存 Node 的调用路径**。随包 node 起不来，网页编辑器就用不了，
    所以它也要真的跑一次 `--version` 才算通过。
    """
    import subprocess
    node = target / ("node.exe" if os.name == "nt" else "node")
    if not node.exists():
        return [{"code": "RUNTIME-008", "path": str(node),
                 "message": f"暂存目录里没有随包 Node：{node}"}]
    try:
        done = subprocess.run([str(node), "--version"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return [{"code": "RUNTIME-008", "path": str(node),
                 "message": f"暂存后的 Node 起不来：{error}"}]
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()[-500:]
        return [{"code": "RUNTIME-008", "path": str(node),
                 "message": f"暂存后的 Node 运行失败（退出 {done.returncode}）："
                            f"{detail}"}]
    if not (done.stdout or "").strip():
        return [{"code": "RUNTIME-008", "path": str(node),
                 "message": "暂存后的 Node 没有输出版本号"}]
    return []


def stage_runtime(target_root: Path | str, prefix: Path | str | None = None,
                  *, copy: bool = False) -> dict:
    """把运行库**按需搬进** `<target_root>/runtime/` 并写 `runtime/staged.json`。

    - `copy=False`（默认）：只**定位并记录**，不动大文件；
    - `copy=True`：真把解释器、Qt、node 复制进去；
    - 缺件一律**具名拒绝**（`RUNTIME-001/002/003`），不静默跳过；
    - `target_root` 不是目录 → `RUNTIME-004`。

    返回 `{"ok", "staged", "problems", "manifest"}`。
    """
    root = Path(target_root)
    if root.exists() and not root.is_dir():
        return {"ok": False, "staged": {}, "manifest": None,
                "problems": [{"code": TARGET_NOT_DIR, "path": str(root),
                              "message": f"{root} 不是目录"}]}
    located = locate_runtime(prefix, root)
    if not located["ok"]:
        return {"ok": False, "staged": {}, "manifest": None,
                "problems": located["problems"]}

    runtime = root / RUNTIME_DIR
    staged: dict[str, str] = {}
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        if copy:
            # C450 `QA-M038-RUNTIME01-v3`：三种位置关系要分开处理——
            # ① 源在别处：按来源实际布局复制；
            # ② 目标**就是**来源（`runtime/` 已在来源里）：原地验证，不自我复制；
            # ③ 目标在来源**之内**：复制时跳过目标树，避免把自己复制进自身。
            python_source = Path(located["python"])
            if _is_relative_to(python_source, runtime):
                pass                          # 已经是暂存位置：原地验证
            else:
                _copy_python(python_source, runtime)
            staged["python"] = f"{RUNTIME_DIR}/python.exe"
            qt_source = Path(located["qt"])
            qt_target = runtime / "PySide6"
            if not _is_relative_to(qt_source, runtime) and not qt_target.exists():
                _copy_entry(qt_source, qt_target)
            staged["qt"] = f"{RUNTIME_DIR}/PySide6"
            node_source = Path(located["node"])
            node_target = runtime / ("node.exe" if os.name == "nt" else "node")
            # 源头已经是目标（发行根里已备 node）就跳过；否则复制到我自己会
            # 撞 WinError 32（文件被占用）
            if node_source.resolve() != node_target.resolve() \
                    and not node_target.exists():
                shutil.copy2(node_source, node_target)
            staged["node"] = f"{RUNTIME_DIR}/{node_target.name}"
        else:
            staged = {
                "python": f"{RUNTIME_DIR}/python.exe",
                "qt": f"{RUNTIME_DIR}/PySide6",
                "node": f"{RUNTIME_DIR}/node.exe",
            }
        manifest = {
            "schemaVersion": "0.2.9",
            "copied": bool(copy),
            "sources": {"python": located["python"], "qt": located["qt"],
                        "node": located["node"]},
            "staged": staged,
        }
    except OSError as error:
        return {"ok": False, "staged": staged, "manifest": None,
                "problems": [{"code": "RUNTIME-005", "path": str(runtime),
                              "message": f"暂存运行库失败\uff1a{error}"}]}
    # C443 `QA-M038-RUNTIME01-v2`：清单只能在 Python 与 Node **两项都通过之后**才写。
    # 原来先写 `copied:true` 再验证，失败后磁盘上仍留着成功清单，与实物不符。
    if copy:
        problems = (verify_staged_python(runtime)
                    + verify_staged_node(runtime))
        if problems:
            # C443：**磁盘状态必须与实物一致**。原来先写 `copied:true` 再验证，
            # 失败后磁盘上仍留着"成功"清单。这里改成显式写一份**失败**清单
            #（`copied: false` + 具名原因），既不留假成功，也让人能看出试过什么。
            failed = dict(manifest)
            failed["copied"] = False
            failed["problems"] = problems
            try:
                (runtime / "staged.json").write_text(
                    json.dumps(failed, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
            except OSError:
                pass                     # 连清单都写不了：下面的返回值仍说明失败
            return {"ok": False, "staged": staged, "manifest": failed,
                    "problems": problems}
    try:
        (runtime / "staged.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except OSError as error:
        return {"ok": False, "staged": staged, "manifest": manifest,
                "problems": [{"code": "RUNTIME-005", "path": str(runtime),
                              "message": f"写暂存清单失败\uff1a{error}"}]}
    return {"ok": True, "staged": staged, "problems": [],
            "manifest": manifest}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="核对和暂存发行运行库")
    parser.add_argument("root", type=Path, help="发行根")
    parser.add_argument("--prefix", type=Path, help="已准备的可移位运行库目录")
    parser.add_argument("--copy", action="store_true", help="复制并实际启动验证")
    arguments = parser.parse_args(argv)
    result = stage_runtime(arguments.root, arguments.prefix, copy=arguments.copy)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
