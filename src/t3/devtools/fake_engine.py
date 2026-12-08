import json
import os
import random
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeEngine(BaseHTTPRequestHandler):
    def _send(self, status, body, content_type="application/json"):

        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):

        if self.path == "/metrics":
            processing, deferred = random.randint(0, 3), random.randint(0, 2)
            self._send(
                200,
                (
                    f"llamacpp:requests_processing {processing}\n"
                    f"llamacpp:requests_deferred {deferred}\n"
                ),
                "text/plain",
            )

        elif self.path == "/health":
            self._send(200, json.dumps({"status": "ok"}))

        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):

        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")

        if self.path == "/v1/chat/completions":
            text = body["messages"][-1]["content"]
            self._send(
                200,
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": f"[{self.server.name}] echo: {text}",
                                }
                            }
                        ]
                    }
                ),
            )

        else:
            self._send(404, json.dumps({"error": "not found"}))

    def log_message(self, *args):
        pass


def make_server(host, port, name=None):

    # The name goes into every answer, so you can see which engine replied
    if name is None:
        node_id = os.getenv("NODE_ID", f"engine-{port}")
        model_type = os.getenv("MODEL_TYPE")
        name = f"{node_id} {model_type}" if model_type else node_id

    server = ThreadingHTTPServer((host, port), FakeEngine)
    server.name = name
    return server


def serve(host, port, name=None):

    server = make_server(host, port, name)
    print(f"Fake llama.cpp engine {server.name} on http://{host}:{port}", flush=True)
    server.serve_forever()
