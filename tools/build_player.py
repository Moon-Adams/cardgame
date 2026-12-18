"""Build a self-contained local Windows player with the staged, licensed runtime."""
from argparse import ArgumentParser
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("python/rules_v1", "packages/contracts/schema", "packages/player/public")
TOOLS = ("start_player.ps1", "serve_player.mjs", "player_worker.py")


def build_player(destination: Path, runtime: Path):
    for dependency in ("python.exe", "node.exe", "python313._pth", "Lib", "licenses"):
        if not (runtime / dependency).exists():
            raise FileNotFoundError(runtime / dependency)
    destination.mkdir(parents=True, exist_ok=False)
    for folder in SOURCES:
        copytree(ROOT / folder, destination / folder, ignore=ignore_patterns("__pycache__", "*.pyc"))
    (destination / "tools").mkdir()
    for filename in TOOLS:
        copy2(ROOT / "tools" / filename, destination / "tools")
    copytree(runtime, destination / "runtime",
             ignore=ignore_patterns("PySide6", "shiboken6", "__pycache__", "*.pyc", "staged.json"))
    (destination / "打开本机玩家.cmd").write_text(
        '@echo off\nsetlocal\nchcp 65001 >nul\n'
        'set "CARDGAME_PYTHON=%~dp0runtime\\python.exe"\n'
        '"%~dp0runtime\\node.exe" "%~dp0tools\\serve_player.mjs" %*\n'
        'if errorlevel 1 pause\n', encoding="utf-8", newline="\r\n")
    (destination / "使用说明.txt").write_text(
        '适用 Windows 电脑，使用现代浏览器。随包提供 Python、Node 和游戏规则服务。请保留整个文件夹。\n双击「打开本机玩家」，保留窗口，浏览器打开显示的本机地址，默认 http://127.0.0.1:8731/ 。\n点「选择对局包」，选择桌面编辑器导出的游戏 JSON。编辑器可单独关闭。\n本机存档放在本程序文件夹下的 .local/player。关服时按 Ctrl+C。\n启动窗口没有显示地址时，先看错误提示。遇到 EADDRINUSE 表示端口正被使用，在此目录运行「打开本机玩家.cmd -Port 8732」换端口。\n找不到 Python 或 Node 时请检查 runtime 文件夹是否完整。也可从本程序目录直接执行下行命令。\nruntime\\node.exe tools\\serve_player.mjs 8731 .local\\player\\matches.sqlite runtime\\python.exe\n', encoding="utf-8-sig")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    build_player(args.destination.resolve(), args.runtime.resolve())
    print(args.destination)
