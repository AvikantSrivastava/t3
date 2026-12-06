"""Stand-in for llama-server, for testing gossip on simple nodes.

Serves the two Prometheus gauges the agent scrapes, plus an echo chat
completion. Stdlib only. Usage: python dev/fake_engine.py [port]
"""

import json
import random
import sys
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
            self._send(200, (
                f"llamacpp:requests_processing {processing}\n"
                f"llamacpp:requests_deferred {deferred}\n"
            ), "text/plain")

        elif self.path == "/health":
            self._send(200, json.dumps({"status": "ok"}))

        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):

        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")

        if self.path == "/v1/chat/completions":
            text = body["messages"][-1]["content"]
            self._send(200, json.dumps({
                "choices": [{"message": {"role": "assistant",
                                         "content": f"echo: {text}"}}]
            }))

        else:
            self._send(404, json.dumps({"error": "not found"}))

    def log_message(self, *args):
        pass


if __name__ == "__main__":

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    ThreadingHTTPServer(("0.0.0.0", port), FakeEngine).serve_forever()
