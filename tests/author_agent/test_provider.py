import json
from types import SimpleNamespace
import unittest

from python.author_agent.provider import CompatibleProvider, drive
from python.author_agent.session import AuthorSession
from .test_tools import sample


def invoke(name, **arguments):
    return dict(name=name, arguments=arguments)


def edit(invocation_id="qaFaceOp", facing="face_up"):
    return invoke("edit_invocation", invocation_id=invocation_id, bindings=dict(facing=facing))


class ScriptedProvider:
    def __init__(self, *rounds):
        self.rounds = iter(rounds)
        self.requests = []

    def request_tools(self, instruction, context, tools, feedback):
        self.requests.append(dict(instruction=instruction, context=context, tools=tools,
                                  feedback=feedback))
        response = next(self.rounds)
        if callable(response):
            return response()
        if isinstance(response, Exception):
            raise response
        return response if isinstance(response, dict) else {"calls": response}


class ProviderTests(unittest.TestCase):
    def test_injected_compatible_transport(self):
        requests = []

        def create(**kwargs):
            requests.append(kwargs)
            if len(requests) == 1:
                return SimpleNamespace(choices=[SimpleNamespace(
                    finish_reason="tool_calls",
                    message=SimpleNamespace(tool_calls=[SimpleNamespace(function=SimpleNamespace(
                        name="edit_invocation", arguments=json.dumps(edit()["arguments"]),
                    ))]),
                )])
            return dict(choices=[dict(finish_reason="stop", message=dict(tool_calls=[]))])

        session = AuthorSession(sample(), "compatible")
        result = drive(session, CompatibleProvider(create, model="fixture", timeout=1.5), "翻到正面")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "first_pass")
        self.assertEqual(result["verification"], "candidate_validated")
        self.assertEqual(requests[0]["model"], "fixture")
        self.assertEqual(requests[0]["timeout"], 1.5)
        self.assertEqual(result["records"][0]["tool"], "edit_invocation")
        self.assertEqual(result["changes"][0]["new"], "face_up")
        self.assertIsNotNone(session.preview)
        self.assertIsNotNone(session.validation)
        self.assertEqual(session.original, sample())
        for tool in requests[0]["tools"]:
            self.assertEqual(tool["type"], "function")
            self.assertEqual(set(tool["function"]), {"name", "description", "parameters"})
        second = json.loads(requests[1]["messages"][1]["content"])
        self.assertEqual(second["feedback"][0]["changes"][0]["new"], "face_up")

    def test_cancellation_ignores_late_response(self):
        session = AuthorSession(sample(), "cancel")
        cancelled = False

        def late():
            nonlocal cancelled
            cancelled = True
            return {"calls": [edit()]}

        provider = ScriptedProvider(late)
        result = drive(session, provider, "翻到正面", cancelled=lambda: cancelled)
        self.assertEqual(result["outcome"], "cancelled")
        self.assertEqual(result["tool_calls"], 0)
        self.assertEqual(session.candidate, session.original)
        drive(session, provider, "翻到正面", cancelled=lambda: cancelled)
        self.assertEqual(len(provider.requests), 1)

    def test_stale_response_cannot_edit_new_revision(self):
        session = AuthorSession(sample(), "old")

        def late():
            session.generation = "new"
            return {"calls": [edit()]}

        result = drive(session, ScriptedProvider(late), "翻到正面")
        self.assertFalse(result["ok"])
        self.assertEqual(result["diagnostics"][0]["stage"], "stale")
        self.assertEqual(session.revision, 0)
        self.assertEqual(session.candidate, session.original)

    def test_refusal_timeout_offline_and_limits(self):
        class RateLimitError(RuntimeError):
            status_code = 429

        class AuthorizationError(RuntimeError):
            status_code = 403

        for response, stage in (
            ({"refusal": "private result"}, "refusal"),
            ({"limit": True}, "provider_limit"),
            (TimeoutError("private endpoint"), "timeout"),
            (ConnectionError("private endpoint"), "offline"),
            (RateLimitError("private endpoint"), "rate_limit"),
            (AuthorizationError("private endpoint"), "provider_denied"),
        ):
            with self.subTest(stage=stage):
                session = AuthorSession(sample(), "errors")
                result = drive(session, ScriptedProvider(response), "翻到正面")
                self.assertEqual(result["outcome"], "manual")
                self.assertEqual(result["diagnostics"][0]["stage"], stage)
                self.assertNotIn("private", str(result))
                self.assertEqual(session.revision, 0)

    def test_recover_malformed_calls_without_dispatching_invalid_arguments(self):
        session = AuthorSession(sample(), "invalid")
        provider = ScriptedProvider(
            {"text": "oops"}, [dict(name="edit_invocation", arguments="{")],
            [edit()], [],
        )
        result = drive(session, provider, "翻到正面")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "repaired")
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["records"][0]["diagnostics"][0]["fieldPath"], "$.args")
        self.assertFalse(provider.requests[1]["feedback"][0]["ok"])

    def test_author_only_tools_and_unknown_tools_are_rejected(self):
        session = AuthorSession(sample(), "manual-apply")
        provider = ScriptedProvider([invoke("apply"), invoke("save"), invoke("shell")], [])
        result = drive(session, provider, "保存")
        self.assertFalse(result["ok"])
        self.assertEqual(session.revision, 0)
        self.assertEqual(result["tool_calls"], 3)
        self.assertTrue(all(not record["ok"] for record in result["records"]))
        self.assertNotIn("apply", {item["name"] for item in provider.requests[0]["tools"]})

    def test_provider_inputs_omit_asset_payloads_and_paths(self):
        project = sample()
        project["document"]["events"][0]["label"] = "secret-label"
        project["document"]["events"][0]["binding"]["assetContents"] = "secret-image"
        project["document"]["events"][0]["binding"]["state"] = r"C:\project with spaces\secret.png"
        project["document"]["events"][0]["fileName"] = "secret-file-name"
        session = AuthorSession(project, "private")
        provider = ScriptedProvider([invoke("get_project")], [])
        drive(session, provider, r"仅查工程 C:\project with spaces\secret-text.png")
        payload = json.dumps(provider.requests, ensure_ascii=False)
        for secret in ("secret-label", "secret-image", "secret.png", "secret-file-name", "secret-text"):
            self.assertNotIn(secret, payload)
        self.assertIn("qaFace", payload)
