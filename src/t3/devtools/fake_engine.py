import json
import os
import random
import re
import struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

MAGIC = b"T3FAKEKV"
BYTES_PER_TOKEN = 4096

VALID_FILENAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,254}")
SLOT_PATH = re.compile(r"/slots/(\d+)")


class EngineState:
    def __init__(self, slot_save_path, n_slots):

        self.slot_save_path = Path(slot_save_path)
        self.lock = Lock()
        self.slots = [{"prompt": "", "n_tokens": 0} for _ in range(n_slots)]
        self.prompt_tokens = 0
        self.predicted_tokens = 0

    def describe(self):

        with self.lock:
            return [
                {"id": i, "is_processing": False, "n_ctx": 8192, **slot}
                for i, slot in enumerate(self.slots)
            ]

    def count(self, prompt, answer):

        with self.lock:
            self.prompt_tokens += len(prompt.split())
            self.predicted_tokens += len(answer.split())

    def remember(self, slot_id, prompt):

        with self.lock:
            self.slots[slot_id] = {"prompt": prompt, "n_tokens": len(prompt.split())}

    def save(self, slot_id, filename):

        with self.lock:
            slot = dict(self.slots[slot_id])

        header = json.dumps(slot).encode()
        padding = random.Random(header).randbytes(slot["n_tokens"] * BYTES_PER_TOKEN)
        data = MAGIC + struct.pack("<I", len(header)) + header + padding

        self.slot_save_path.mkdir(parents=True, exist_ok=True)
        (self.slot_save_path / filename).write_bytes(data)

        return {
            "id_slot": slot_id,
            "filename": filename,
            "n_saved": slot["n_tokens"],
            "n_written": len(data),
        }

    def restore(self, slot_id, filename):

        data = (self.slot_save_path / filename).read_bytes()

        if not data.startswith(MAGIC):
            raise ValueError("not a slot save file")

        (length,) = struct.unpack_from("<I", data, len(MAGIC))
        start = len(MAGIC) + 4
        slot = json.loads(data[start : start + length])

        with self.lock:
            self.slots[slot_id] = slot

        return {
            "id_slot": slot_id,
            "filename": filename,
            "n_restored": slot["n_tokens"],
            "n_read": len(data),
        }

    def erase(self, slot_id):

        with self.lock:
            n_erased = self.slots[slot_id]["n_tokens"]
            self.slots[slot_id] = {"prompt": "", "n_tokens": 0}

        return {"id_slot": slot_id, "n_erased": n_erased}


class FakeEngine(BaseHTTPRequestHandler):
    @property
    def engine(self):

        return self.server.engine

    def _send(self, status, body, content_type="application/json"):

        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, body):

        self._send(status, json.dumps(body))

    def do_GET(self):

        if self.path == "/metrics":
            processing, deferred = random.randint(0, 3), random.randint(0, 2)
            self._send(
                200,
                (
                    f"llamacpp:requests_processing {processing}\n"
                    f"llamacpp:requests_deferred {deferred}\n"
                    f"llamacpp:prompt_tokens_total {self.engine.prompt_tokens}\n"
                    f"llamacpp:tokens_predicted_total {self.engine.predicted_tokens}\n"
                ),
                "text/plain",
            )

        elif self.path == "/health":
            self._json(200, {"status": "ok"})

        elif self.path == "/slots":
            self._json(200, self.engine.describe())

        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):

        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        url = urlsplit(self.path)

        if url.path == "/v1/chat/completions":
            text = body["messages"][-1]["content"]
            answer = f"[{self.server.name}] echo: {text}"

            slot_id = body.get("id_slot", -1)
            slot_id = slot_id if 0 <= slot_id < len(self.engine.slots) else 0
            prompt = "\n".join(m["content"] for m in body["messages"])
            self.engine.remember(slot_id, f"{prompt}\n{answer}")
            self.engine.count(prompt, answer)

            if body.get("stream"):
                chunks = [
                    {"choices": [{"delta": {"content": w + " "}}]}
                    for w in answer.split()
                ]
                events = [f"data: {json.dumps(c)}\n\n" for c in chunks] + [
                    "data: [DONE]\n\n"
                ]
                self._send(200, "".join(events), "text/event-stream")
                return

            self._json(
                200,
                {"choices": [{"message": {"role": "assistant", "content": answer}}]},
            )

        elif url.path == "/apply-template":
            self._json(
                200, {"prompt": "\n".join(m["content"] for m in body["messages"])}
            )

        elif url.path == "/completion":
            prompt, *tokens = body["prompt"]
            self._complete(prompt, tokens, body["n_predict"])

        elif match := SLOT_PATH.fullmatch(url.path):
            self._slot_action(int(match[1]), parse_qs(url.query), body)

        else:
            self._json(404, {"error": "not found"})

    def _complete(self, prompt, tokens, n_predict):

        answer = f"[{self.server.name}] echo: {prompt}"
        words = [
            word if i == 0 else f" {word}" for i, word in enumerate(answer.split(" "))
        ]
        start = len(tokens)
        segment = words[start : start + n_predict]
        finished = start + len(segment) >= len(words)

        self.engine.remember(0, prompt + "".join(words[: start + len(segment)]))
        self.engine.count(prompt, "".join(segment))

        chunks = [
            {"content": word, "tokens": [start + i], "stop": False}
            for i, word in enumerate(segment)
        ]
        chunks.append(
            {
                "content": "",
                "tokens": [],
                "stop": True,
                "stop_type": "eos" if finished else "limit",
                "tokens_predicted": len(segment),
            }
        )
        events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
        self._send(200, events, "text/event-stream")

    def _slot_action(self, slot_id, query, body):

        action = query.get("action", [""])[0]
        filename = body.get("filename", "")

        if slot_id >= len(self.engine.slots):
            return self._json(400, {"error": "Invalid slot ID"})

        if action in {"save", "restore"} and not VALID_FILENAME.fullmatch(filename):
            return self._json(400, {"error": "Invalid filename"})

        try:
            if action == "save":
                result = self.engine.save(slot_id, filename)
            elif action == "restore":
                result = self.engine.restore(slot_id, filename)
            elif action == "erase":
                result = self.engine.erase(slot_id)
            else:
                return self._json(400, {"error": "Invalid action"})
        except (OSError, ValueError) as exc:
            return self._json(400, {"error": f"Unable to {action} slot: {exc}"})

        self._json(200, result)

    def log_message(self, *args):
        pass


def make_server(host, port, name=None, slot_save_path=None, n_slots=4):

    if name is None:
        node_id = os.getenv("NODE_ID", f"engine-{port}")
        model_type = os.getenv("MODEL_TYPE")
        name = f"{node_id} {model_type}" if model_type else node_id

    slot_save_path = slot_save_path or os.getenv("SLOT_SAVE_PATH", "/var/lib/t3/slots")

    server = ThreadingHTTPServer((host, port), FakeEngine)
    server.name = name
    server.engine = EngineState(slot_save_path, n_slots)
    return server


def serve(host, port, name=None, slot_save_path=None, n_slots=4):

    server = make_server(host, port, name, slot_save_path, n_slots)
    print(
        f"Fake llama.cpp engine {server.name} on http://{host}:{port}, "
        f"{n_slots} slots saved to {server.engine.slot_save_path}",
        flush=True,
    )
    server.serve_forever()
