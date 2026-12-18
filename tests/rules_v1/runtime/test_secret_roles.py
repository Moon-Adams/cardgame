"""TASK-17F 后续验收：秘密角色分配与披露。

覆盖：同随机源得到同一分配（可复现）；一一分配不重不漏；数量/空角色/重复玩家拒绝；
`role_of` 未知玩家拒绝；`reveal` 只影响该玩家且重复披露拒绝；`public_payload` 只含已披露身份
（未披露者绝不出现）；`to_payload`/`from_payload` 往返；非法载荷 ValueError。
未覆盖：角色含义与技能（A）、前端遮屏（E）。
"""
from __future__ import annotations

import random
import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.secret_roles import RoleAssignment, SecretRoles, assign_roles

PLAYERS = ("p1", "p2", "p3")
ROLES = ("werewolf", "seer", "villager")


class TestAssign(unittest.TestCase):
    def test_same_seed_gives_same_assignment(self):
        first = assign_roles(random.Random(7), PLAYERS, ROLES)
        second = assign_roles(random.Random(7), PLAYERS, ROLES)
        self.assertEqual(first, second)

    def test_assignment_is_a_permutation(self):
        roles = assign_roles(random.Random(3), PLAYERS, ROLES)
        self.assertEqual(sorted(item.role for item in roles.assignments), sorted(ROLES))
        self.assertEqual(sorted(item.player for item in roles.assignments), sorted(PLAYERS))

    def test_count_mismatch_rejected(self):
        with self.assertRaises(BusinessFailure):
            assign_roles(random.Random(1), PLAYERS, ROLES[:2])

    def test_empty_inputs_and_duplicates_rejected(self):
        with self.assertRaises(BusinessFailure):
            assign_roles(random.Random(1), (), ())
        with self.assertRaises(BusinessFailure):
            assign_roles(random.Random(1), ("p1", "p1"), ("a", "b"))
        with self.assertRaises(BusinessFailure):
            assign_roles(random.Random(1), ("p1",), ("",))


class TestPrivacy(unittest.TestCase):
    def _roles(self) -> SecretRoles:
        return assign_roles(random.Random(11), PLAYERS, ROLES)

    def test_role_of_reads_private_role(self):
        roles = self._roles()
        self.assertIn(roles.role_of("p1"), ROLES)
        with self.assertRaises(BusinessFailure):
            roles.role_of("nobody")

    def test_public_payload_hides_unrevealed(self):
        roles = self._roles()
        self.assertEqual(roles.public_payload(), {"revealed": {}})
        revealed = roles.reveal("p2")
        self.assertEqual(revealed.public_payload(),
                         {"revealed": {"p2": roles.role_of("p2")}})
        self.assertNotIn("p1", revealed.public_payload()["revealed"])

    def test_reveal_twice_and_unknown_rejected(self):
        roles = self._roles().reveal("p1")
        with self.assertRaises(BusinessFailure):
            roles.reveal("p1")
        with self.assertRaises(BusinessFailure):
            roles.reveal("nobody")

    def test_reveal_is_immutable(self):
        roles = self._roles()
        roles.reveal("p1")
        self.assertFalse(roles.is_revealed("p1"))     # 原对象不变

    def test_payload_roundtrip_keeps_revealed_flags(self):
        roles = self._roles().reveal("p3")
        restored = SecretRoles.from_payload(roles.to_payload())
        self.assertEqual(restored, roles)
        self.assertEqual(restored.public_payload(), roles.public_payload())

    def test_invalid_payload(self):
        with self.assertRaises(ValueError):
            SecretRoles.from_payload({"assignments": [{"player": "p1"}]})
        with self.assertRaises(ValueError):
            SecretRoles.from_payload({"assignments": "nope"})
        self.assertEqual(SecretRoles.from_payload(None), SecretRoles())

    def test_duplicate_players_rejected_at_construction(self):
        with self.assertRaises(BusinessFailure):
            SecretRoles((RoleAssignment("p1", "a"), RoleAssignment("p1", "b")))


if __name__ == "__main__":
    unittest.main()
