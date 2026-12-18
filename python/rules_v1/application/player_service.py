"""Formal player match creation and recovery from the authority store."""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field, fields, replace
import json
import random
import secrets
import sqlite3
from uuid import uuid4

from ..compiler import compile_package
from ..domain.errors import BusinessFailure, ExecutionError
from ..model.loader import load_method_catalog, schema_dir_for_version
from ..runtime.card_cycle import CardCycle
from ..runtime.host_runtime import HostState, capture_rng, restore_rng
from ..runtime.init import initialize_match
from ..runtime.match_runtime import MatchRuntime
from ..runtime.opening_checkpoint import _restore_state
from ..runtime.recovery import recover
from ..runtime.region_commit import _decode, _encode
from ..runtime.store import SQLiteStore, pack_history
from .player_opening import PlayerCursor, open_player_runtime, waiting_cursor
from .player_package import PlayerPackage, load_player_package
from .player_projection import project_seat as project_seat
from .service import MatchService

_FORMAT = "player-match/1"
_RUNTIME_EXCLUSIONS = frozenset(("compiled", "state", "_start", "rng", "invocation_visibility", "visibility"))


class PlayerServiceError(ValueError):
    def __init__(self, code: str, path: str, message: str) -> None:
        self.code = code
        self.path = path
        self.message = message
        super().__init__(f"{code} {path or '/'}: {message}")


@dataclass(frozen=True)
class PlayerSeat:
    player_id: str
    seat_id: str


@dataclass
class ActiveMatch:
    match_id: str
    package: PlayerPackage
    runtime: MatchRuntime
    seats: tuple[PlayerSeat, ...]
    cursor: PlayerCursor
    take_token: str = field(repr=False)
    recovery_token: str = field(repr=False)
    _package_bytes: bytes = field(repr=False)
    seat_token: str | None = field(default=None, repr=False)
    current_player: str | None = None

    def neutral(self) -> dict[str, str]:
        from .player_handoff import neutral_screen
        return neutral_screen(self)


def _seats(runtime: MatchRuntime) -> tuple[PlayerSeat, ...]:
    owned = runtime.state.seats
    used = set(owned.values())
    seats = []
    for index, player in enumerate(runtime.state.players, 1):
        seat = owned.get(player)
        if seat is None:
            seat = player
            if seat in used:
                seat = f"seat-{index}"
                while seat in used:
                    seat += "-"
            used.add(seat)
        seats.append(PlayerSeat(player, seat))
    return tuple(seats)


def _asset_digests(package: PlayerPackage) -> dict[str, str]:
    return {asset.assetId: asset.contentDigest for asset in package.authorPackage.assets}


def _payload(match: ActiveMatch) -> dict:
    rt = match.runtime
    start = rt._start
    assert start is not None
    attrs = {f.name: getattr(rt, f.name) for f in fields(rt) if f.name not in _RUNTIME_EXCLUSIONS}
    cycle = getattr(rt, "card_cycle", None)
    return {
        "format": _FORMAT,
        "matchId": match.match_id,
        "revision": rt.revision,
        "packageBase64": base64.b64encode(match._package_bytes).decode("ascii"),
        "packageDigest": match.package.packageDigest,
        "authorDigest": rt.compiled.authorDigest,
        "assetDigests": _asset_digests(match.package),
        "regionOrder": list(rt.state.regions),
        "runtime": pack_history(_encode(attrs)),
        "start": _encode((start.progress, start.committed, start.selected_global)),
        "host": rt.host.to_payload(),
        "rng": capture_rng(rt.rng),
        "cycle": cycle.flow if cycle else None,
        "cycleHistory": _encode(getattr(rt, "cycle_history", ())),
        "seats": [asdict(seat) for seat in match.seats],
        "cursor": asdict(match.cursor),
        "takeToken": match.take_token,
        "recoveryToken": match.recovery_token,
        "seatToken": match.seat_token,
        "currentPlayer": match.current_player,
    }


def _compile(package: PlayerPackage):
    author = package.authorPackage
    try:
        directory = schema_dir_for_version(author.schemaVersion)
        compiled, diagnostics = compile_package(author, load_method_catalog(directory), {})
    except (BusinessFailure, ExecutionError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise PlayerServiceError("COMPILE_FAILED", "", "无法编译游戏规则") from exc
    errors = [item for item in diagnostics if item.severity == "error"]
    if compiled is None or errors:
        first = errors[0] if errors else next(iter(diagnostics), None)
        if first:
            raise PlayerServiceError("COMPILE_FAILED", "", f"{first.code} {first.message}")
        raise PlayerServiceError("COMPILE_FAILED", "", "无法编译游戏规则")
    return compiled


def _restore_runtime(package: PlayerPackage, record, compiled) -> MatchRuntime:
    data = record.extras
    board = _restore_state(record.snapshot)
    # SQLite's canonical snapshots sort dictionary keys. Preserve the table's
    # actual presentation order, including dynamically created regions.
    order = data.get("regionOrder", list(board.regions))
    if len(order) != len(board.regions) or set(order) != set(board.regions):
        raise ValueError("stored region order differs from snapshot")
    board = replace(board, regions={key: board.regions[key] for key in order})
    attrs = _decode(data["runtime"])
    controls = attrs.pop("_flow_controls")
    if attrs["flow_start"] != package.authorPackage.initialSetup["flowStart"]:
        raise ValueError("stored opening configuration differs")
    rt = MatchRuntime(state=board, compiled=compiled, rng=restore_rng(data["rng"]), **attrs)
    rt._flow_controls = controls
    rt._start.progress, rt._start.committed, rt._start.selected_global = _decode(data["start"])
    rt.host = HostState.from_payload(data["host"])
    if data["cycle"] is not None:
        rt.card_cycle = CardCycle.from_flow(compiled.flowIndex[data["cycle"]], compiled.eventIndex)
        rt.cycle_history = _decode(data["cycleHistory"])
    if (rt.state.match_id != record.match_id or rt.host.lifecycle.match_id != record.match_id
            or rt.state.package_ref != compiled.packageId
            or rt.state.semantic_version != compiled.semanticVersion
            or rt.revision != record.revision or rt.flow_start_progress.phase not in ("ready", "ended")):
        raise ValueError("stored match identity differs")
    return rt


def _restored_cursor(data: dict, runtime: MatchRuntime) -> PlayerCursor:
    cursor = PlayerCursor(**{**data, "eligible_players": tuple(data["eligible_players"])})
    if not cursor.handoff_id or cursor != waiting_cursor(runtime, cursor.flow_id, cursor.handoff_id):
        raise ValueError("stored window differs from the active flow")
    return cursor


class PlayerService:
    def __init__(self, store: SQLiteStore):
        self.store = store
        self.matches: dict[str, ActiveMatch] = {}

    def create(self, packageBytes: bytes) -> ActiveMatch:
        package = load_player_package(packageBytes)
        try:
            return self._create(package, packageBytes)
        except PlayerServiceError as exc:
            if (exc.code in ("COMPILE_FAILED", "INITIAL_SETUP_FAILED", "OPENING_FAILED")
                    and json.loads(packageBytes).get("format") == "cardgame-project"):
                raise PlayerServiceError(exc.code, "/document" + exc.path, exc.message) from exc
            raise

    def _create(self, package: PlayerPackage, raw: bytes) -> ActiveMatch:
        compiled = _compile(package)
        match_id = f"pm-{uuid4().hex}"
        author = package.authorPackage
        try:
            initial = initialize_match(author, match_id, card_index=compiled.cardIndex,
                                       material_index=compiled.materialIndex)
        except (BusinessFailure, TypeError, ValueError, KeyError, AttributeError) as exc:
            message = exc.message if isinstance(exc, BusinessFailure) else "游戏初始配置无效"
            raise PlayerServiceError("INITIAL_SETUP_FAILED", "/initialSetup", message) from exc
        try:
            staged = MatchService()
            staged.create_match(compiled, initial.state, match_id=match_id,
                                flow_start=author.initialSetup["flowStart"], rng=random.Random())
            runtime = staged.matches[match_id]
            runtime.host = HostState(lifecycle=initial.host)
            cursor = open_player_runtime(runtime, package.entryFlowId)
        except (BusinessFailure, ExecutionError, ValueError, TypeError, KeyError, AttributeError) as exc:
            message = exc.message if isinstance(exc, BusinessFailure) else "开局规则无法执行"
            raise PlayerServiceError("OPENING_FAILED", "/initialSetup/flowStart", message) from exc
        seats = _seats(runtime)
        if not seats or not cursor.eligible_players:
            raise PlayerServiceError("OPENING_FAILED", "/initialSetup/flowStart", "对局没有可接手的席位")
        match = ActiveMatch(match_id, package, runtime, seats, cursor,
                            "take-" + secrets.token_urlsafe(32),
                            "recovery-" + secrets.token_urlsafe(32), raw)
        try:
            with self.store.conn:
                self.store.conn.execute("BEGIN IMMEDIATE")
                if match_id in self.matches or self.store.latest_revision(match_id) is not None:
                    raise PlayerServiceError("CREATE_FAILED", "", "对局标识已占用")
                if not self.store.commit(match_id, runtime.revision, runtime.state, _payload(match)):
                    raise PlayerServiceError("CREATE_FAILED", "", "未能保存新对局")
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            if isinstance(exc, PlayerServiceError):
                raise
            raise PlayerServiceError("CREATE_FAILED", "", "未能保存新对局") from exc
        self.matches[match_id] = match
        return match

    def command(self, request: dict) -> dict:
        """Handle a validated formal player command, after transport validation."""
        from .player_commands import dispatch
        return dispatch(self, request)

    def restore(self, match_id: str) -> ActiveMatch:
        cached = self.matches.get(match_id)
        try:
            if cached is not None:
                # A second process can take the same table without moving the board.
                # Recheck both the revision and the current authority before any read or replay.
                current = self.store.conn.execute(
                    "SELECT revision, json_extract(payload, '$.seatToken'), json_extract(payload, '$.takeToken') "
                    "FROM commit_extras WHERE match_id=? ORDER BY revision DESC LIMIT 1",
                    (match_id,)).fetchone()
                if current == (cached.runtime.revision, cached.seat_token, cached.take_token):
                    return cached
                self.matches.pop(match_id, None)
            record = recover(self.store, match_id)
            data = record.extras
            if record.revision is None:
                raise PlayerServiceError("MATCH_NOT_FOUND", "/matchId", "找不到已提交的对局")
            if (not data or data.get("format") != _FORMAT or data.get("matchId") != match_id
                    or data.get("revision") != record.revision or not record.snapshot):
                raise ValueError("missing committed formal match")
            raw = base64.b64decode(data["packageBase64"], validate=True)
            package = load_player_package(raw)
            compiled = _compile(package)
            if (data["packageDigest"] != package.packageDigest or data["authorDigest"] != compiled.authorDigest
                    or data["assetDigests"] != _asset_digests(package)):
                raise ValueError("stored package digest differs")
            runtime = _restore_runtime(package, record, compiled)
            seats = tuple(PlayerSeat(**row) for row in data["seats"])
            cursor = _restored_cursor(data["cursor"], runtime)
            take, recovery = data["takeToken"], data["recoveryToken"]
            if (seats != _seats(runtime) or not isinstance(take, str) or not take.startswith("take-")
                    or not isinstance(recovery, str) or not recovery.startswith("recovery-")):
                raise ValueError("stored host identity differs")
            match = ActiveMatch(match_id, package, runtime, seats, cursor, take, recovery, raw,
                                data.get("seatToken"), data.get("currentPlayer"))
            if match.seat_token is not None or match.current_player is not None:
                from .player_handoff import designated_player
                if (not isinstance(match.seat_token, str) or not match.seat_token
                        or match.current_player not in runtime.state.players
                        or (cursor.phase not in ("idle", "ended")
                            and match.current_player != designated_player(match))):
                    raise ValueError("stored seat does not match the active handoff")
        except (BusinessFailure, ExecutionError, sqlite3.Error, OSError, ValueError, TypeError,
                KeyError, AttributeError, IndexError, OverflowError) as exc:
            if isinstance(exc, PlayerServiceError) and exc.code == "MATCH_NOT_FOUND":
                raise
            raise PlayerServiceError("RESTORE_FAILED", "/matchId", "无法恢复已提交的对局") from exc
        self.matches[match_id] = match
        return match
