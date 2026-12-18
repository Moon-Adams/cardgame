"""Gate the formal player's private view behind the current local handoff."""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace
from secrets import compare_digest, token_urlsafe
from uuid import uuid4

from ..model.identity import ObjectRef
from ..runtime import response_windows
from .observer_service import invalidate_observer_grants
from .player_projection import project_seat
from .player_service import ActiveMatch, PlayerServiceError


def _credential_error(field: str) -> PlayerServiceError:
    return PlayerServiceError("NOT_AVAILABLE", "/" + field, "请确认当前接手席位。")


def _matches_token(provided: str, expected: str | None) -> bool:
    return (isinstance(provided, str) and provided.isascii() and expected is not None
            and compare_digest(provided, expected))


def _waiting(match: ActiveMatch) -> tuple[tuple[str, ...], Collection[str]]:
    """Read the live roster and identities already collected by the authority."""
    rt, cursor = match.runtime, match.cursor
    if cursor.phase == "response":
        row = response_windows.pending(rt)
        if (row and row["phase"] == "collect" and row["windowId"] == cursor.window_id
                and rt.flow_instance(row["parent"]) == row["sourceInstance"]
                and rt.flow_instance(row["child"]) == row["childInstance"]):
            players = tuple(p for p in row["players"]
                            if p in cursor.eligible_players and rt.state.participation.get(p, "playing") == "playing")
            if not response_windows.ready(row, players):
                return players, row["answers"].keys()
        return (), ()
    if cursor.phase == "input":
        batch = rt.input_round
        if (batch and batch.round_id == cursor.window_id and not rt.input_sealed
                and not batch.locked):
            players = tuple(p for p in batch.eligible_players() if p in cursor.eligible_players)
            from .player_opening import private_rotation
            if private_rotation(rt):
                roster = cursor.eligible_players
                return roster, roster[:rt.input_binding.get("visited", 0)]
            if not batch.is_complete():
                return players, batch.responses.keys()
        return (), ()
    return cursor.eligible_players, ()


def _designated(match: ActiveMatch, players: tuple[str, ...], submitted: Collection[str]) -> str:
    current = match.current_player
    if current is not None and match.cursor.phase in ("idle", "ended") and current in players:
        return current
    player = next((p for p in players if p not in submitted), None)
    if player is None:
        raise PlayerServiceError("NOT_AVAILABLE", "", "当前没有可接手的席位。")
    return player


def designated_player(match: ActiveMatch) -> str:
    return _designated(match, *_waiting(match))


def neutral_screen(match: ActiveMatch) -> dict[str, str]:
    players, submitted = _waiting(match)
    player = _designated(match, players, submitted)
    seat = next((row for row in match.seats if row.player_id == player), None)
    if seat is None:
        raise PlayerServiceError("NOT_AVAILABLE", "", "当前没有可接手的席位。")
    completed = sum(p in submitted for p in players)
    progress = f"{completed}/{len(players)}"
    if match.cursor.phase == "action":
        from ..runtime import movement_turn
        rt, cursor = match.runtime, match.cursor
        if rule := movement_turn.rule(rt, cursor.flow_id, cursor.state_id):
            # Public roll totals are part of movement progress. No selection,
            # private record, object id or prior seat credential crosses a handoff.
            turn = movement_turn.state(rt.state, rule)
            total = turn.get("lastValue")
            reason = {"noMove": "没有可走的棋，换下一队", "streakLimit": "达到连掷上限，换下一队",
                      "entered": "已入场", "moved": "已走完"}.get(turn.get("lastOutcome"))
            progress = f"上次掷出 {total} 点 · {reason}" if reason and total is not None else "准备掷骰"
    return {"seatLabel": seat.seat_id, "progress": progress,
            "handoffId": match.cursor.handoff_id}


def take(match: ActiveMatch, take_token: str) -> dict:
    """Bind the current handoff once, then reuse that credential on a retry."""
    if not _matches_token(take_token, match.take_token):
        raise _credential_error("takeToken")
    player = designated_player(match)
    if match.seat_token is None:
        match.seat_token = "seat-" + token_urlsafe(32)
        match.current_player = player
    elif player != match.current_player:
        raise _credential_error("takeToken")
    return {"seatToken": match.seat_token, **project_seat(match, require_seat(match, match.seat_token))}


def require_seat(match: ActiveMatch, seat_token: str) -> ObjectRef:
    player = match.current_player
    if (not _matches_token(seat_token, match.seat_token)
            or player is None or player not in match.runtime.state.players
            or player != designated_player(match)):
        raise _credential_error("seatToken")
    return ObjectRef(match.match_id, "player", player)


def after_submit(match: ActiveMatch, previous_player: str) -> dict:
    """Continue the same seat or clear its grants before returning a neutral screen."""
    if previous_player != match.current_player or match.seat_token is None:
        raise _credential_error("seatToken")
    if designated_player(match) == previous_player:
        return project_seat(match, require_seat(match, match.seat_token))

    match.seat_token = None
    match.current_player = None
    match.take_token = "take-" + token_urlsafe(32)
    match.cursor = replace(match.cursor, handoff_id=uuid4().hex)
    invalidate_observer_grants(match.runtime)
    return {"phase": "handoff", "screen": neutral_screen(match), "takeToken": match.take_token}
