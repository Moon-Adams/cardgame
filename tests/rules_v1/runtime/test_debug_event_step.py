"""The author's step command releases exactly one real player event."""
import tempfile
import unittest
from pathlib import Path

from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.region_commit import ResumeMatch
from tests.rules_v1.runtime.test_host_fields import game, open_match


class DebugStepTests(unittest.TestCase):
    def test_restore_paused_and_run_one(self):
        for capacity in (0, 1):
            doc = game(capacity)
            m, session = open_match(doc)
            rt = session.runtime
            req = InvocationRequest(requestId="debug", matchId=session.match_id, stateInstance=rt.state_instance,
                                    invocationSpecId="damage", playerId="p1", inputVersion=rt.revision,
                                    viewGeneration=rt.revision)
            adm = rt.defer_action(session.port, req)
            self.assertEqual(adm.status, "accepted", adm)
            session.port.pause_at("move")
            result = m.schedule_command(session.session_id, "until", "run")
            self.assertEqual(result["schedule"]["phase"], "breakpoint", result)
            self.assertFalse(rt.region_records)
            self.assertEqual(rt.submit_invocation(req), adm)
            self.assertFalse(rt.submission_results)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/"break.sqlite"
                m.save_match(session.session_id, path)
                m, session = open_match(doc, ResumeMatch(path))
                rt = session.runtime
                step = m.schedule_command(session.session_id, "next", "step_event")
                self.assertTrue(step["ok"], step)
                self.assertEqual(len(session.port.trace), 1)
                self.assertFalse(rt.deferred_actions)
                receipt = rt.submit_invocation(req)
                self.assertEqual(receipt.executionRef, adm.executionRef)
                self.assertEqual(receipt.status, "accepted" if capacity else "rejected")
                self.assertEqual(rt.state.placements["C9"].region_id, "D" if capacity else "H")
                self.assertTrue(m.schedule_command(session.session_id, "next", "step_event")["replayed"])
                self.assertEqual(len(session.port.trace), 1)
