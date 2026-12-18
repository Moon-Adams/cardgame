"""Opt-in local exchange for a user-selected model client. No process or network."""
import json
from pathlib import Path
import time
from uuid import uuid4


class LocalExchange:
    def __init__(self, directory, *, timeout=240, cancelled=lambda: False):
        self.directory = Path(directory)
        self.timeout = timeout
        self.cancelled = cancelled

    def request_tools(self, instruction, context, tools, feedback):
        ident = uuid4().hex
        packet = dict(protocol="author-tools/1", requestId=ident,
                      instruction=instruction, context=context, tools=tools, feedback=feedback)
        folder = self.directory
        temp = folder / (ident + ".tmp")
        request = folder / ("request-" + ident + ".json")
        answer = folder / ("answer-" + ident + ".json")
        temp.write_text(json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(request)
        until = time.monotonic() + self.timeout
        try:
            while time.monotonic() < until:
                if self.cancelled():
                    raise InterruptedError
                if answer.is_file():
                    if answer.is_symlink() or answer.stat().st_size > 1024 * 1024:
                        raise ValueError("模型回复无法读取")
                    data = json.loads(answer.read_text(encoding="utf-8-sig"))
                    if not isinstance(data, dict) or data.get("requestId") != ident:
                        raise ValueError("模型回复已过期")
                    return data
                time.sleep(.15)
            raise TimeoutError
        finally:
            request.unlink(missing_ok=True)
