"""Persistence parity for short and long formal games."""
from dataclasses import dataclass
import json
import unittest

from rules_v1.runtime.region_commit import _encode, _decode
from rules_v1.runtime.store import pack_history, encode_match_snapshot, _decode_match_snapshot


@dataclass
class Logs:
    movement_data: dict
    role_data: dict
    facility_dice: dict
    owners: dict
    controllers: dict


class HistoryTests(unittest.TestCase):
    def test_large_snapshot_and_legacy_read_the_same(self):
        log = {"turns": [{"seat": "蓝队", "n": i, "path": list(range(24))} for i in range(1300)]}
        data = Logs(log, {"round": 3}, {}, {}, {})
        old = encode_match_snapshot(data)
        compact = encode_match_snapshot(data, compact=True)
        self.assertLess(len(compact), len(old))
        self.assertEqual(_decode_match_snapshot(old), _decode_match_snapshot(compact))
        self.assertEqual(json.loads(compact)["role_data"], {"round": 3})

    def test_typed_roundtrip_preserves_tuples_and_author_text(self):
        data = {("蓝队", i): ["zlib-json/1", "作者文字", (i, i + 1)] for i in range(1000)}
        raw = _encode(data)
        self.assertEqual(_decode(raw), data)
        packed = pack_history(raw)
        self.assertEqual(packed[0], "zlib-json/1")
        self.assertEqual(_decode(json.loads(json.dumps(packed))), data)
