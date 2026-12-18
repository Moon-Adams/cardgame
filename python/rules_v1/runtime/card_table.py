"""Ordered draw piles and per-seat hands shared by configurable turn policies."""
from ..compiler.host_fields import FieldError
from ..domain import match, region
from ..domain.errors import BusinessFailure
from .draw_atomic import draw_top

PATH = "/initialSetup/turnPolicy/rules"


def hands(rules):
    return {row["playerId"]: row["handId"] for row in rules["seats"]}


def validate(doc, policy, *, reserve=1):
    rules, players = policy["rules"], policy["players"]
    setup = doc["initialSetup"]
    zones = {row["id"] for row in doc["definitions"] if row["kind"] == "region"}
    size = rules["handSize"]
    cards = {row["id"] for row in setup["cards"]}
    pile = [row["member"] for row in setup.get("placements", ()) if row["region"] == rules["deck"]]
    if (type(size) is not int or size < 1 or size * len(players) + reserve > len(pile)
            or len(pile) != len(set(pile)) or not set(pile) <= cards):
        raise FieldError(PATH + "/handSize", "请在牌堆放足可发的牌，并保留所需的余牌")
    assigned = hands(rules)
    areas = {rules["deck"], rules["discard"], *assigned.values()}
    if (set(assigned) != set(players) or len(rules["seats"]) != len(players)
            or len(areas) != 2 + len(players) or not areas <= zones):
        raise FieldError(PATH + "/seats", "请为每人指定独立的手牌区，和牌堆、弃牌区分开")
    if any(row["region"] in areas - {rules["deck"]} for row in setup["placements"]):
        raise FieldError(PATH + "/seats", "发牌前请清空手牌和弃牌区")
    return set(pile)


def shuffle(board, source, rng):
    zone = board.region(source)
    members = list(zone.members)
    rng.shuffle(members)
    return board.with_region(region.reorder(zone, members))


def seat_order(players, first, direction=1):
    start = players.index(first)
    return [players[(start + i * direction) % len(players)] for i in range(len(players))]


def deal(board, policy, first, rng):
    rules, players = policy["rules"], policy["players"]
    deck = rules["deck"]
    by_player = hands(rules)
    for name in (rules["discard"], *by_player.values()):
        if members := board.region(name).members:
            board = match.transfer_members(board, name, deck, members)
    board = shuffle(board, deck, rng)
    for _ in range(rules["handSize"]):
        for player in seat_order(players, first):
            board, _ = draw_top(board, deck, by_player[player], 1)
    return board


def choice(key, label, values, names=None):
    values = list(values)
    return dict(parameterId=key, kind="choice", label=label,
                options=[dict(kind="value", value=v) for v in values],
                optionLabels=list(names) if names is not None else list(map(str, values)))


def require(condition, message):
    if not condition:
        raise BusinessFailure("BUSINESS-001", message)
