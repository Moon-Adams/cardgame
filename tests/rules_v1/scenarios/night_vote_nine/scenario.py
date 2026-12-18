"""Rebuild the editable Nine at Night materials and export via the Qt editor."""
import argparse
import json
from pathlib import Path
from runpy import run_path

from native_author import material_document, rules_document

ROOT = Path(__file__).resolve().parents[4]
GAME_FOLDER = ROOT / "examples" / "rules-v1" / "night-vote-nine"
NAME = "九人夜议"
AUTHOR_FILE = NAME + "·工程.json"
PLAYER_FILE = NAME + "·玩家.json"
MATERIAL_FILE = NAME + "·物料.json"
PROMPTS = {
    "狼选人选席": ("狼人选择", "今晚的目标"),
    "预言家查验选席": ("预言家查验", "查验谁的阵营"),
    "女巫救毒选席": ("女巫救人", "是否使用救药"),
    "猎人夜间行动选席": ("猎人反击", "反击目标"),
    "女巫用毒选席": ("女巫用毒", "用毒目标"),
    "白天投票选席": ("白天投票", "投票目标"),
    "猎人行动选席": ("猎人反击", "反击目标"),
}


def _banner():
    def text(element_id, content, x, y, width, height, size, color, background):
        return {"id": element_id, "kind": "text", "x": x, "y": y, "width": width,
                "height": height, "zIndex": 0, "binding": {},
                "style": {"text": content, "fontSize": size, "color": color,
                          "backgroundColor": background, "shape": "rectangle"}}

    return {"canvas": {"width": 700, "height": 174}, "elements": [
        text("title", NAME, 22, 20, 656, 63, 27, "#fff0da", "#252942"),
        text("seatNote", "九席同桌 · 请在交接后查看自己的身份和选择",
             22, 96, 656, 44, 16, "#e5e9f7", "#313854"),
    ]}


def make_project(folder):
    practice = ROOT / "reports" / "codex" / "usability" / "20261218-night" / "九人夜议.json"
    project = json.loads(practice.read_bytes())
    document = project["document"]
    document["packageId"] = "night-vote-nine"
    document["metadata"]["name"] = NAME
    start = document["initialSetup"]["flowStart"]
    start["states"].insert(0, {"id": start["entryState"], "actors": [], "input": "locked",
                               "enterEvents": []})
    for window in document["flows"][0]["inputRounds"]:
        action, field = PROMPTS[window["id"]]
        window["collection"]["prompt"] = {"action": action, "field": field}
    document["presentation"] = _banner()

    materials = material_document.empty_material_package(NAME + "次数标记", 1)
    materials["materials"] = [row for row in document["definitions"] if row["kind"] == "material"]
    document["definitions"] = [row for row in document["definitions"] if row["kind"] != "material"]
    material_path = folder / MATERIAL_FILE
    if material_path.exists():
        raise FileExistsError(material_path)
    saved = material_document.save_material_package(materials, material_path)
    if not saved.ok:
        raise ValueError(saved.diagnostics)
    imported = rules_document.import_material_snapshot(project, material_path.read_text(encoding="utf-8"))
    if not imported.ok:
        raise ValueError(imported.diagnostics)
    return imported.project


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--complete", action="store_true")
    args = parser.parse_args()
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    for name in (AUTHOR_FILE, PLAYER_FILE, MATERIAL_FILE):
        if (folder / name).exists():
            raise FileExistsError(folder / name)
    qt_export = ROOT / "reports" / "codex" / "initial-demo" / "lg2" / "p10" / "export_qt.py"
    project = make_project(folder)
    if args.complete:
        public = {"kind": "public"}
        project["document"]["initialSetup"]["observerRules"].append(
            dict(kind="result", id="final", audience=public, fields={"faction": public}))
    run_path(str(qt_export))["save_export"](project, folder, NAME + ("·全局" if args.complete else ""))
