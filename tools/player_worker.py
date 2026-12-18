"""One local SQLite authority for the standalone player. stdin and stdout carry JSON lines."""
import base64
import binascii
import json
from pathlib import Path
import sys

from referencing import Resource

from rules_v1.application.player_package import PlayerPackageError
from rules_v1.application.player_service import PlayerService, PlayerServiceError
from rules_v1.model.loader import SCHEMA_DIR, build_registry, validate
from rules_v1.runtime.store import SQLiteStore


ROOT = SCHEMA_DIR.parent
SCHEMA = json.loads((ROOT / "player-platform-v1.schema.json").read_bytes())
RECEIPT = json.loads((ROOT / "player-receipt-v1.schema.json").read_bytes())
REGISTRY = build_registry(ROOT / "player-view/1").with_resource(SCHEMA["$id"], Resource.from_contents(SCHEMA))
REGISTRY = REGISTRY.with_resource(RECEIPT["$id"], Resource.from_contents(RECEIPT))


def failure(code, path, message):
    return {"ok": False, "error": {"code": code, "path": path, "message": message}}


def _operation(service, request):
    operation = request["operation"]
    if operation == "create":
        try:
            raw = base64.b64decode(request["packageBase64"], validate=True)
        except (ValueError, binascii.Error):
            return failure("INVALID_FILE", "/packageBase64", "文件传输不完整，请重新选择。")
        match = service.create(raw)
        return dict(ok=True, game=dict(matchId=match.match_id, packageDigest=match.package.packageDigest),
                    phase="handoff", screen=match.neutral(), takeToken=match.take_token,
                    recoveryToken=match.recovery_token)
    return dict(ok=True, **service.command(request))


def handle_request(service, request):
    if not isinstance(request, dict):
        return None
    schema = RECEIPT if request.get("version") == "player-receipt/1" else SCHEMA
    if validate(request, schema, "#/$defs/request", REGISTRY):
        return None
    message = {key: request[key] for key in ("version", "operation", "requestId")}
    try:
        result = _operation(service, request)
    except (PlayerPackageError, PlayerServiceError) as exc:
        result = failure(exc.code, exc.path, exc.message)
    response = {**message, **result}
    if validate(response, schema, "#/$defs/reply", REGISTRY):
        return {**message, **failure("INVALID_REPLY", "", "无法显示这局游戏的状态。")}
    return response


def main(database):
    path = Path(database)
    path.parent.mkdir(parents=True, exist_ok=True)
    store = SQLiteStore(str(path))
    try:
        service = PlayerService(store)
        print('{"ready":true}', flush=True)
        for line in sys.stdin:
            try:
                request = json.loads(line, parse_constant=_reject_constant)
                response = handle_request(service, request)
                wire = json.dumps(response, allow_nan=False, separators=(",", ":"))
            except (json.JSONDecodeError, RecursionError, ValueError):
                wire = "null"
            except Exception:
                # Do not expose package contents, machine paths or tracebacks to the page.
                wire = '{"unavailable":true}'
            print(wire, flush=True)
    finally:
        store.close()


def _reject_constant(_):
    raise ValueError("invalid JSON number")


if __name__ == "__main__":
    main(sys.argv[1])
