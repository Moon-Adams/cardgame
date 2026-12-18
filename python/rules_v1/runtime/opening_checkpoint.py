"""Paused author starts only. The game snapshot and opening cursor share one commit."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import tempfile

from ..model.identity import LocationRef, ObjectRef
from ..model.instance import MatchState, RegionPolicy, PlacementRecord, RegionState, RegionTemplate
from .flow_start import FlowStartProgress
from .host_runtime import HostState, capture_rng, restore_rng
from .match_runtime import MatchRuntime
from .recovery import commit_segment, recover
from .store import SQLiteStore


def _restore_state(data):
    data = dict(data)
    def restore_policy(value):
        policy = dict(value)
        for name in ("member_kinds", "balance_kinds", "stock_kinds"):
            if policy.get(name) is not None:
                policy[name] = tuple(policy[name])
        return RegionPolicy(**policy)

    for name in ("reserved_instance_ids", "retired_region_ids", "host_history", "batch_history", "score_history", "hand_history", "vote_history", "compare_history", "penalty_history", "trade_history"):
        data[name] = tuple(data.get(name, ()))
    data["region_templates"] = {
        key: RegionTemplate(capacities=row["capacities"], policy=restore_policy(row["policy"]))
        for key, row in data.get("region_templates", {}).items()}
    regions = {}
    for key, row in data["regions"].items():
        row = dict(row)
        row["policy"] = restore_policy(row["policy"])
        row["members"] = tuple(row["members"])
        ref = row.get("space_ref")
        if ref:
            row["space_ref"] = LocationRef(ObjectRef(**ref["mapRef"]), ref["locationId"])
        regions[key] = RegionState(**row)
    data["regions"] = regions
    for step in data.get("movement_data", {}).get("active", {}).values():
        progress = step.get("progress")
        if progress and isinstance(progress.get("route"), list):
            step["progress"] = {**progress, "route": tuple(progress["route"])}
    data["placements"] = {key: PlacementRecord(**value) for key, value in data["placements"].items()}
    data["players"] = tuple(data["players"])
    if data.get("player_count") is not None:
        data["player_count"] = tuple(data["player_count"])
    return MatchState(**data)


def save_opening(path, runtime, entries, breakpoints):
    progress = runtime.flow_start_progress
    if not progress or progress.phase not in ("entry", "global"):
        raise ValueError("请在开局暂停时保存进度")
    extras = {
        "format": "paused-opening/1", "digest": runtime.compiled.authorDigest,
        "config": runtime.flow_start, "progress": progress.as_dict(),
        "committed": sorted(runtime._start.committed),
        "selected": sorted(runtime._start.selected_global),
        "host": runtime.host.to_payload(), "rng": capture_rng(runtime.rng),
        "draws": runtime.draw_records, "instances": runtime.flow_instance_seq,
        "entries": entries, "breakpoints": sorted(breakpoints),
    }
    path = Path(path)
    if path.exists():
        raise ValueError("请另选一个新文件名，以保留原有记录")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        file = Path(folder) / "start.sqlite"
        with closing(SQLiteStore(str(file))) as store:
            if not commit_segment(store, runtime.state.match_id, runtime.revision, runtime.state, extras):
                raise ValueError("未保存开局进度")
        # Publishing a new file must not overwrite an existing database.
        os.link(file, path)


def recover_opening(path, compiled, config):
    with closing(SQLiteStore()) as store:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as source:
            source.backup(store.conn)
        matches = store.conn.execute("SELECT DISTINCT match_id FROM snapshots LIMIT 2").fetchall()
        if len(matches) != 1:
            raise ValueError("请选择单局开局进度")
        record = recover(store, matches[0][0])
    meta = record.extras or {}
    if (meta.get("format") != "paused-opening/1" or meta.get("digest") != compiled.authorDigest
            or not config or meta.get("config") != config):
        raise ValueError("进度与当前规则不匹配，请打开保存进度时使用的工程")
    progress = FlowStartProgress(**meta["progress"])
    state = _restore_state(record.snapshot)
    runtime = MatchRuntime(state, compiled, revision=record.revision,
                           flow_instance_seq=meta["instances"], flow_start=config,
                           rng=restore_rng(meta["rng"]), draw_records=meta["draws"])
    runtime.host = HostState.from_payload(meta["host"])
    start = runtime._start
    sequence = (start.schedule if progress.phase == "global" else
                start.states[config["entryState"]]["enterEvents"])
    if (state.match_id != record.match_id or runtime.host.lifecycle.match_id != record.match_id
            or progress.phase not in ("global", "entry") or not progress.requestId
            or not 0 <= progress.index < len(sequence) or sequence[progress.index] != progress.eventId):
        raise ValueError("开局进度与事件不匹配")
    start.committed = {tuple(pair) for pair in meta["committed"]}
    start.selected_global = set(meta["selected"])
    start.progress = progress
    return runtime, meta["entries"], meta["breakpoints"]
