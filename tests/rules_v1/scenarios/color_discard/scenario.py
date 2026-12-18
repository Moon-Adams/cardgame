"""原创色路接力。牌表包含四种颜色和两种无色符号，每张牌可在编辑器中修改。"""
from tests.rules_v1.scenarios.card_project import export, face, project

COLORS = {"珊瑚": "#ad3e41", "苔绿": "#20694b", "靛蓝": "#344c96", "琥珀": "#965606"}
RANKS = list("01234567") + ["回航", "绕站", "浪涌", "换旗", "雷阵"]


def make_project(complete=False):
    cards, assets = [], []
    for color, ink in {**COLORS, "无色": "#513a68"}.items():
        wild = color == "无色"
        for rank in (RANKS[-2:] if wild else RANKS[:-2]):
            attrs = dict(
                颜色=dict(type="enum", enumValues=[*COLORS, "无色"], default=color),
                牌面=dict(type="enum", enumValues=RANKS, default=rank),
                可选色=dict(type="bool", default=wild),
                限缺色=dict(type="bool", default=rank == "雷阵"),
                能起牌=dict(type="bool", default=rank.isdigit()),
                牌分=dict(type="integer", default=int(rank) if rank.isdigit() else
                         {"雷阵": 35, "换旗": 25}.get(rank, 15)),
                加抽=dict(type="integer", default={"浪涌": 2, "雷阵": 4}.get(rank, 0)),
                反向=dict(type="bool", default=rank == "回航"),
                跳过=dict(type="bool", default=rank == "绕站"))
            label = ("" if wild else color) + rank
            assets.append(face(label, label, ink, attrs))
            for number in range({"0": 1, "7": 1, "换旗": 4}.get(rank, 2)):
                cards.append(dict(id=f"{label}-{number+1}", definitionId=label))
    cfg = dict(kind="match-discard/1", handSize=7, deck="补给堆", discard="航线",
               colors=list(COLORS), colorField="颜色", rankField="牌面", wildField="可选色",
               restrictedField="限缺色", firstField="能起牌")
    if complete:
        cfg["effects"] = dict(targetScore=200, penaltyLimit=4, reportPenalty=2,
                              draw="加抽", reverse="反向", skip="跳过", points="牌分")
    pair = project("色路接力", dict(zip("ABCD", ("东席", "南席", "西席", "北席"))),
                   assets, cards, cfg, "100de373-ea8a-422e-854b-36da90bd1be8")

    if complete:
        public = dict(kind="public")
        pair[1]["document"]["initialSetup"]["observerRules"] = [dict(kind="result", id="final",
            audience=public, fields={k: public for k in ("winner", "reason", *("total:" + p for p in "ABCD"))})]
    return pair


if __name__ == "__main__":
    import sys
    complete = "--complete" in sys.argv
    export(make_project(complete), sys.argv[1], "色路接力" + ("·全局" if complete else ""))
