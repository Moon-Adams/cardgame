"""SQLite 权威存储（P3）：保存对局快照、回执、随机与索引。

每次段提交一个数据库事务；同 match_id+revision 重复提交保持一次（幂等）；
恢复按 revision 加载最新快照。使用 Python 内置 sqlite3，快照经 JSON 序列化。

TASK-11 第一批补充 `commit`：快照与宿主附加状态（capabilities/termination 等）在同一事务
写入，任一序列化/写入失败都不留下部分数据。完整八断点恢复矩阵仍按 TASK-11 后续批次交付。
"""
from __future__ import annotations

import base64
import json
import sqlite3
import zlib
from dataclasses import asdict
from typing import Any, Mapping

from rules_v1.model.instance import MatchState


_PACKED = "zlib-json/1"


def pack_history(value):
    """Compress large repetitive logs in new player commits without dropping a revision."""
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    if len(raw) < 65536:
        return value
    encoded = base64.b64encode(zlib.compress(raw, level=1)).decode("ascii")
    return [_PACKED, encoded] if len(encoded) < len(raw) else value


def unpack_history(value):
    if isinstance(value, list) and len(value) == 2 and value[0] == _PACKED:
        try:
            return json.loads(zlib.decompress(base64.b64decode(value[1], validate=True)))
        except zlib.error as error:
            raise ValueError("存档记录无法还原") from error
    return value


def encode_match_snapshot(state: MatchState, *, compact=False) -> str:
    snapshot = asdict(state)
    for field in ("owners", "controllers"):
        relations = snapshot[field]
        if relations:
            snapshot[field] = [
                [kind, identifier, value]
                for (kind, identifier), value in sorted(relations.items())
            ]
    if compact:
        for key in ("movement_data", "facility_dice", "role_data"):
            if snapshot.get(key):
                snapshot[key] = pack_history(snapshot[key])
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True)


def _decode_match_snapshot(payload: str) -> dict[str, Any]:
    snapshot = json.loads(payload)
    for key in ("movement_data", "facility_dice", "role_data"):
        if key in snapshot:
            snapshot[key] = unpack_history(snapshot[key])
    for field in ("owners", "controllers"):
        rows = snapshot.get(field)
        if isinstance(rows, list):
            snapshot[field] = {
                (kind, identifier): tuple(value) if field == "controllers" else value
                for kind, identifier, value in rows
            }
    return snapshot


class SQLiteStore:
    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS snapshots ("
            "match_id TEXT NOT NULL, revision INTEGER NOT NULL, snapshot TEXT NOT NULL,"
            "PRIMARY KEY (match_id, revision))")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS receipts ("
            "match_id TEXT NOT NULL, request_id TEXT NOT NULL, status TEXT NOT NULL,"
            "PRIMARY KEY (match_id, request_id))")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS commit_extras ("
            "match_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,"
            "PRIMARY KEY (match_id, revision))")
        # R12-02a：按请求保存最小进度（游标 + 协调回执），主键 (match_id, request_id)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS durable_requests ("
            "match_id TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,"
            "cursor_json TEXT, receipt_json TEXT, revision INTEGER NOT NULL,"
            "PRIMARY KEY (match_id, request_id))")

    def save_snapshot(self, match_id: str, revision: int, state: MatchState) -> bool:
        """保存快照；同 match_id+revision 重复提交保持一次（幂等）。"""
        snapshot = encode_match_snapshot(state)
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO snapshots (match_id, revision, snapshot) VALUES (?,?,?)",
            (match_id, revision, snapshot))
        self.conn.commit()
        return cur.rowcount == 1  # True 表示新写入，False 表示已存在（幂等）

    def load_snapshot(self, match_id: str) -> dict[str, Any] | None:
        cur = self.conn.execute(
            "SELECT snapshot FROM snapshots WHERE match_id=? ORDER BY revision DESC LIMIT 1",
            (match_id,))
        row = cur.fetchone()
        return _decode_match_snapshot(row[0]) if row else None

    def commit(self, match_id: str, revision: int, state: MatchState,
               extras: Mapping[str, Any] | None = None,
               durable_request: Mapping[str, Any] | None = None) -> bool:
        """段提交（TASK-11 基础）：快照与附加状态在同一事务写入。

        序列化在开启事务前完成，任一序列化失败都不写入任何表；事务内失败回滚。
        `durable_request`（R12-02a：`{request_id, request_digest, cursor_json, receipt_json}`）
        与业务状态写入**同一事务**，避免出现“业务已提交、请求进度未写”的重付窗口。
        返回 True 表示本次新写入（幂等重复提交返回 False）。
        """
        snapshot = encode_match_snapshot(state, compact=(extras or {}).get("format") == "player-match/1")
        payload = json.dumps(dict(extras or {}), ensure_ascii=False, sort_keys=True)
        durable = (None if durable_request is None else
                   json.dumps(dict(durable_request), ensure_ascii=False, sort_keys=True))
        with self.conn:  # 成功提交、异常回滚
            # R13-01b：同上——只有高于当前头的版本才写入（同一事务内判定）
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO snapshots (match_id, revision, snapshot) "
                "SELECT ?,?,? WHERE NOT EXISTS ("
                "SELECT 1 FROM snapshots WHERE match_id=? AND revision>=?)",
                (match_id, revision, snapshot, match_id, revision))
            if cur.rowcount != 1:
                # 同版本或过期版本：整段不改写，也不写请求记录
                return False
            extra = self.conn.execute(
                "INSERT INTO commit_extras (match_id, revision, payload) VALUES (?,?,?)",
                (match_id, revision, payload))
            if extra.rowcount != 1:
                raise sqlite3.IntegrityError("missing commit metadata")
            if durable is not None:
                record = json.loads(durable)
                receipt = self.conn.execute(
                    "INSERT OR REPLACE INTO durable_requests "
                    "(match_id, request_id, request_digest, cursor_json, receipt_json, revision) "
                    "VALUES (?,?,?,?,?,?)",
                    (match_id, record["request_id"], record.get("request_digest", ""),
                     record.get("cursor_json"), record.get("receipt_json"), revision))
                if receipt.rowcount != 1:
                    raise sqlite3.IntegrityError("missing durable request")
        return cur.rowcount == 1

    def load_extras(self, match_id: str) -> dict[str, Any] | None:
        """按最新 revision 读取同一事务提交的附加状态。"""
        cur = self.conn.execute(
            "SELECT payload FROM commit_extras WHERE match_id=? ORDER BY revision DESC LIMIT 1",
            (match_id,))
        row = cur.fetchone()
        return json.loads(row[0]) if row else None


    def get_durable_request(self, match_id: str, request_id: str) -> dict[str, Any] | None:
        """R12-02a：按请求读取最后进度（与业务提交同事务写入）。"""
        cur = self.conn.execute(
            "SELECT request_digest, cursor_json, receipt_json, revision "
            "FROM durable_requests WHERE match_id=? AND request_id=?",
            (match_id, request_id))
        row = cur.fetchone()
        if row is None:
            return None
        digest, cursor_json, receipt_json, revision = row
        return {
            "request_digest": digest,
            "cursor": json.loads(cursor_json) if cursor_json else None,
            "receipt": json.loads(receipt_json) if receipt_json else None,
            "revision": revision,
        }

    def save_receipt(self, match_id: str, request_id: str, status: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO receipts (match_id, request_id, status) VALUES (?,?,?)",
            (match_id, request_id, status))
        self.conn.commit()

    def load_receipt(self, match_id: str, request_id: str) -> str | None:
        cur = self.conn.execute(
            "SELECT status FROM receipts WHERE match_id=? AND request_id=?",
            (match_id, request_id))
        row = cur.fetchone()
        return row[0] if row else None

    def latest_revision(self, match_id: str) -> int | None:
        """已提交的最新 revision；用于恢复与八断点核对。"""
        cur = self.conn.execute(
            "SELECT MAX(revision) FROM snapshots WHERE match_id=?", (match_id,))
        row = cur.fetchone()
        return row[0] if row and row[0] is not None else None

    def load_receipts(self, match_id: str) -> dict[str, str]:
        """该对局已提交的全部回执（requestId → status），按 requestId 排序。"""
        cur = self.conn.execute(
            "SELECT request_id, status FROM receipts WHERE match_id=? ORDER BY request_id",
            (match_id,))
        return {rid: status for rid, status in cur.fetchall()}

    def has_extras_at(self, match_id: str, revision: int) -> bool:
        """该 revision 是否有同事务附加状态（用于恢复期完整性核对）。"""
        cur = self.conn.execute(
            "SELECT COUNT(*) FROM commit_extras WHERE match_id=? AND revision=?",
            (match_id, revision))
        row = cur.fetchone()
        return bool(row and row[0])

    def close(self) -> None:
        self.conn.close()


__all__ = ["SQLiteStore"]
