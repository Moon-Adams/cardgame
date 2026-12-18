"""Local Qt match journal. Commit order also covers changes without a board revision."""
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass, fields
from functools import wraps
from pathlib import Path
import json
import os
import sqlite3
import tempfile

from .event_queue import EventQueue
from .flow_control import FlowControls, FlowExecution
from .flow_start import FlowStartProgress
from .host_runtime import HostState, capture_rng, restore_rng
from .input_request import InputReply
from .input_round import InputRound, Participant
from .match_runtime import InputReceipt, InvocationRequest, MatchRuntime
from .opening_checkpoint import _restore_state
from .region_checkpoint import RegionCheckpoint, RegionCheckpointEntry, RegionFrozenCandidate
from .region_condition_batch import ConditionBatchItem
from .region_event_debug import RegionEventDebugPort, RegionEventItem, RegionEventTrace
from .region_event_plan import RegionEventPlan
from .region_occurrence import RegionCommitRecord
from .region_scheduler import RegionSchedulerState
from .region_segment_execution import RegionMethodCall
from .scoring import ScoreBoard
from .store import SQLiteStore


FORMAT = "author-match/1"
_TYPES = {cls.__name__: cls for cls in (
    FlowControls, FlowExecution, FlowStartProgress, InputReply, InputReceipt, InvocationRequest, Participant,
    EventQueue, RegionCheckpoint, RegionCheckpointEntry, RegionFrozenCandidate, ConditionBatchItem,
    RegionEventItem, RegionEventTrace, RegionEventPlan, RegionCommitRecord, RegionSchedulerState,
    RegionMethodCall, ScoreBoard,
)}
_COLLECTIONS = {cls.__name__: cls for cls in (list, tuple, set, frozenset)}


def _encode(value):
    """Keep tags outside the author data. Restore only named game records."""
    if value is None or type(value) in (str, int, bool, float):
        return value
    kind = type(value).__name__
    if _TYPES.get(kind) is type(value):
        return [kind, {f.name: _encode(getattr(value, f.name)) for f in fields(value)}]
    if _COLLECTIONS.get(kind) is type(value):
        items = [_encode(x) for x in value]
        if isinstance(value, (set, frozenset)):
            items.sort(key=json.dumps)
        return [kind, items]
    if isinstance(value, dict):
        return ["dict", [[_encode(k), _encode(v)] for k, v in value.items()]]
    if isinstance(value, InputRound):
        return ["round", _encode(vars(value))]
    raise ValueError(f"本次对局含尚不支持保存的记录 {kind}")


def _decode(value):
    if isinstance(value, list) and value and value[0] == "zlib-json/1":
        from .store import unpack_history
        value = unpack_history(value)
    if not isinstance(value, list):
        return value
    kind, items = value
    if kind == "dict":
        return {_decode(k): _decode(v) for k, v in items}
    if kind == "round":
        data = _decode(items)
        answers, locked, generation = (data.pop(k) for k in ("responses", "locked", "view_generation"))
        data["participants"] = list(data["participants"].values())
        evidence = data.pop("evidence", None)
        batch = InputRound(**data)
        if evidence is not None:
            batch.evidence = evidence
        batch.responses, batch.locked, batch.view_generation = answers, locked, generation
        return batch
    if kind in _COLLECTIONS:
        return _COLLECTIONS[kind](_decode(x) for x in items)
    return _TYPES[kind](**{k: _decode(v) for k, v in items.items()})


@dataclass(frozen=True)
class ResumeMatch:
    path: Path


@dataclass
class Journal:
    path: Path
    position: int = 0
    writing: bool = False


def _payload(session):
    rt, port = session.runtime, session.port
    if (rt.compiled.schemaVersion != "0.2.12" or session.plan_source != "author"
            or session.local_play is not None or session.closed or port.queue.active
            or rt.visibility or rt.invocation_visibility):
        raise ValueError("请使用 0.2.12 工程，在本机调试的一条完整事件结束后保存")
    start = rt._start
    if start and start.progress.phase != "ready":
        raise ValueError("开局暂停时请使用保存开局进度")
    skip = {"runtime", "port", "document", "local_play", "journal"}
    controls = {f.name: getattr(session, f.name) for f in fields(session) if f.name not in skip}
    skip = {"compiled", "state", "_start", "rng", "invocation_visibility", "visibility"}
    runtime = {f.name: getattr(rt, f.name) for f in fields(rt) if f.name not in skip}
    return {
        "format": FORMAT, "digest": session.author_digest, "match": session.match_id,
        "runtime": _encode(runtime), "session": _encode(controls),
        "start": _encode((start.progress, start.committed, start.selected_global)) if start else None,
        "host": rt.host.to_payload(), "rng": capture_rng(rt.rng),
        "port": _encode((port.items, port.queue, port.status, port.trace, port.breakpoints)),
    }


def _write(session, journal, data):
    position = journal.position + 1
    data["position"] = position
    if journal.position and not journal.path.is_file():
        raise ValueError("对局文件已移走，请重新保存到新文件")
    with closing(SQLiteStore(str(journal.path))) as store:
        if journal.position:
            previous = store.load_extras(session.match_id)
            if not previous or previous.get("position") != journal.position:
                raise ValueError("对局文件已更新，请重新打开后继续")
        if not store.commit(session.match_id, position, session.runtime.state, data):
            raise ValueError("当前进度已经过期，请重新打开对局")
    journal.position = position


def begin(session, path):
    path = Path(path).resolve()
    if path.exists():
        raise ValueError("请另选新文件名，保留原对局")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        journal = Journal(Path(folder) / "match.sqlite")
        _write(session, journal, _payload(session))
        os.link(journal.path, path)
    journal.path = path
    session.journal = journal


def restore(path, compiled, document, session_type):
    path = Path(path).resolve(strict=True)
    with closing(SQLiteStore()) as store:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.backup(store.conn)
        matches = store.conn.execute("SELECT DISTINCT match_id FROM snapshots LIMIT 2").fetchall()
        if len(matches) != 1:
            raise ValueError("请选择单局调试进度")
        match_id = matches[0][0]
        data = store.load_extras(match_id)
        if (not data or data.get("format") != FORMAT or data.get("match") != match_id
                or data.get("digest") != compiled.authorDigest or compiled.schemaVersion != "0.2.12"):
            raise ValueError("对局记录与当前规则工程不匹配")
        board = _restore_state(store.load_snapshot(match_id))
    attrs = _decode(data["runtime"])
    controls = attrs.pop("_flow_controls")
    if attrs.get("flow_start") != (document.get("initialSetup") or {}).get("flowStart"):
        raise ValueError("流程开局设置已更改")
    rt = MatchRuntime(state=board, compiled=compiled, rng=restore_rng(data["rng"]), **attrs)
    rt._flow_controls = controls
    if rt.observer_state:
        from ..application.observer_service import invalidate_observer_grants
        invalidate_observer_grants(rt)
    if rt._start:
        rt._start.progress, rt._start.committed, rt._start.selected_global = _decode(data["start"])
    rt.host = HostState.from_payload(data["host"])
    items, queue, status, trace, breaks = _decode(data["port"])
    mapping = {item.instance_id: item for item in items}
    if (queue.active or any(key not in mapping for key in queue.pending)
            or board.match_id != match_id or rt.host.lifecycle.match_id != match_id
            or any(item.match_id != match_id or item.plan.author_digest != compiled.authorDigest
                   for item in items)):
        raise ValueError("对局、队列和工程版本不一致")
    if rt.paid_cursor:
        cursor = rt.paid_cursor
        last = rt.region_records[-1] if rt.region_records else None
        if (not last or last.segment != "payment" or cursor["record"] != last.id
                or cursor["item"] != last.itemId or queue.pending[:1] != [last.itemId]
                or cursor["event"] != mapping[last.itemId].plan.event_id or cursor["event"] != last.eventId
                or cursor["revision"] != rt.revision or last.afterRevision != rt.revision):
            raise ValueError("已支付的记录与待继续事件不一致")
    port = RegionEventDebugPort(rt, items, queue, mapping, status)
    port.trace, port.breakpoints = trace, breaks
    session = session_type(runtime=rt, port=port, document=deepcopy(document),
                           journal=Journal(path, data["position"]), **_decode(data["session"]))
    if session.match_id != match_id or session.author_digest != compiled.authorDigest:
        raise ValueError("会话来源不一致")
    return session


@contextmanager
def transaction(session):
    """Publish cursor and outcome together. Preserve live Qt bindings on rollback."""
    journal = getattr(session, "journal", None)
    if not journal or journal.writing:
        yield
        return
    before = deepcopy(session)
    journal.writing = True
    try:
        yield
        data = _payload(session)
        if data != _payload(before) or before.runtime.state != session.runtime.state:
            _write(session, journal, data)
    except Exception:
        runtime = session.runtime
        vars(runtime).clear()
        vars(runtime).update(vars(before.runtime))
        before.runtime = before.port.runtime = runtime
        vars(session).update(vars(before))
        raise
    finally:
        journal.writing = False


def journalled(operation):
    @wraps(operation)
    def call(manager, session_id, *args, **kwargs):
        session = manager.sessions.get(session_id) if isinstance(session_id, str) else None
        if (not getattr(session, "journal", None)
                or operation.__name__ == "command" and (
                    args[1] if len(args) > 1 else kwargs.get("operation")) in ("status", "close")):
            return operation(manager, session_id, *args, **kwargs)
        try:
            with transaction(session):
                return operation(manager, session_id, *args, **kwargs)
        except (ValueError, OSError, sqlite3.Error) as error:
            return {"ok": False, "stage": "save", "error": {"stage": "save", "message": str(error)}}
    return call
