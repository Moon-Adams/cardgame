"""Serialize local player authority, original click identity and match commit."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from secrets import compare_digest, token_hex
import sqlite3

from ..domain.errors import BusinessFailure
from .player_actions import resolve_action
from .player_service import ActiveMatch, PlayerServiceError, _payload, project_seat


def _error(message="请确认当前接手席位。", path="", code="NOT_AVAILABLE"):
    return PlayerServiceError(code, path, message)


def _digest(request):
    raw = json.dumps(request, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def _candidate(match):
    # Immutable package/compiled definitions may be shared. Runtime and credentials cannot.
    return deepcopy(match, {id(match.package): match.package, id(match.runtime.compiled): match.runtime.compiled})


def _publish(service, old: ActiveMatch, candidate: ActiveMatch, record=None):
    """A take changes host credentials only. A click commits the board and receipt together."""
    store = service.store
    key = old.match_id
    previous = old.runtime.revision
    extras = _payload(candidate)
    with store.conn:
        store.conn.execute("BEGIN IMMEDIATE")
        current = store.load_extras(key)
        if (not current or current.get("revision") != previous or
                current.get("seatToken") != old.seat_token or current.get("takeToken") != old.take_token):
            service.matches.pop(key, None)
            raise _error("对局已更新，请重新查看。", code="STALE_MATCH")
        if record is None:
            count = store.conn.execute(
                "UPDATE commit_extras SET payload=? WHERE match_id=? AND revision=?",
                (json.dumps(extras, ensure_ascii=False, sort_keys=True), key, previous)).rowcount
            if count != 1:
                raise sqlite3.IntegrityError("cannot record seat")
        else:
            rt = candidate.runtime
            if rt.revision <= previous or not store.commit(key, rt.revision, rt.state, extras, record):
                raise _error("这次操作未提交，请重新查看。", code="STALE_MATCH")
    service.matches[key] = candidate


def _neutral_receipt(match, request, saved):
    receipt = saved.get("receipt") if saved else None
    if (not receipt or match.seat_token is not None or receipt.get("phase") != "handoff"
            or saved["revision"] != match.runtime.revision
            or receipt["screen"]["handoffId"] != match.cursor.handoff_id):
        raise _error()
    return receipt


def _recover(match, request, saved):
    # A refresh can lose an in-flight response. Never store the private arguments in the browser.
    receipt = _neutral_receipt(match, request, saved)
    proof = sha256(request["seatToken"].encode()).hexdigest()
    if not compare_digest((saved.get("cursor") or {}).get("submittedBy", ""), proof):
        raise _error()
    return receipt


def _replay(match, request, saved):
    from .player_handoff import require_seat
    if match.seat_token is None and compare_digest(saved["request_digest"], _digest(request)):
        return _neutral_receipt(match, request, saved)
    require_seat(match, request["seatToken"])
    if saved["request_digest"] != _digest(request):
        raise _error("这个请求号已用于其他操作。", "/requestId", "REQUEST_CONFLICT")
    receipt = saved["receipt"]
    if not receipt or saved["revision"] != match.runtime.revision:
        raise _error("已处理过这次操作，请查看最新进度。", "/requestId", "ALREADY_PROCESSED")
    if receipt.get("phase") == "handoff":
        raise _error()
    if "error" in receipt:
        raise PlayerServiceError(**receipt["error"])
    return receipt


def _submit(service, match, request):
    from .player_execution import execute_action
    from .player_handoff import after_submit, require_seat
    request_id = request["requestId"]
    previous = service.store.get_durable_request(match.match_id, request_id)
    if previous is not None:
        return _replay(match, request, previous)

    seat = require_seat(match, request["seatToken"])
    candidate = _candidate(match)
    view = project_seat(candidate, seat)["view"]
    for field in ("snapshotId", "revision", "viewGeneration"):
        if request[field] != view[field] or type(request[field]) is not type(view[field]):
            raise _error("桌面已更新，请重新选择。", "/" + field, "STALE_VIEW")
    action = resolve_action(candidate, seat, request["actionId"], request["windowId"])
    if action is None:
        raise _error("当前不能执行这个动作。", "/actionId", "STALE_ACTION")
    error = None
    try:
        execute_action(candidate, seat, action, request["arguments"], request_id)
    except PlayerServiceError as failure:
        if not getattr(failure, "commit_required", False):
            raise
        error = failure
    candidate.cursor = replace(candidate.cursor, handoff_id=match.cursor.handoff_id)
    if error:
        receipt = {"error": {"code": error.code, "path": error.path, "message": error.message}}
    else:
        receipt = dict(after_submit(candidate, seat.instanceId), receiptId=token_hex(16),
                       game={"matchId": match.match_id, "packageDigest": match.package.packageDigest})
    record = dict(request_id=request_id, request_digest=_digest(request),
                  cursor_json=json.dumps({"stage": "sealed", "window": candidate.cursor.window_id,
                                          "submittedBy": sha256(request["seatToken"].encode()).hexdigest()}),
                  receipt_json=json.dumps(receipt, allow_nan=False))
    _publish(service, match, candidate, record)
    if error:
        raise error
    return receipt


def dispatch(service, request):
    from .player_handoff import neutral_screen, require_seat, take
    try:
        match = service.restore(request["matchId"])
        if request["packageDigest"] != match.package.packageDigest:
            raise _error()
        game = {"matchId": match.match_id, "packageDigest": match.package.packageDigest}
        op = request["operation"]
        if op == "handoff" and compare_digest(request["recoveryToken"].encode(), match.recovery_token.encode()):
            return dict(game=game, phase="handoff", screen=neutral_screen(match))
        if op == "recover" and request.get("version") == "player-receipt/1":
            return _recover(match, request, service.store.get_durable_request(match.match_id, request["requestId"]))
        if op == "take":
            candidate = _candidate(match)
            result = take(candidate, request["takeToken"])
            if candidate.seat_token != match.seat_token:
                _publish(service, match, candidate)
            return dict(game=game, **result)
        if op == "view":
            return dict(game=game, **project_seat(match, require_seat(match, request["seatToken"])))
        if op == "submit":
            return _submit(service, match, request)
        raise _error()
    except (sqlite3.Error, OSError) as exc:
        raise _error("无法保存对局，请核对本地存档后重试。", code="STORE_FAILED") from exc
    except (BusinessFailure, PermissionError) as exc:
        raise _error() from exc
