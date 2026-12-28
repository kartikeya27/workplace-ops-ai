"""Docker CI only. Fixed transport responses for two fixtures, with no model inference."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json


class SimulatedOllama(BaseHTTPRequestHandler):
    def reply(self, payload):
        content = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path != "/api/tags":
            return self.send_error(404)
        self.reply({"models": [{"name": "llama3.2:latest", "digest": "1" * 64}]})

    def do_POST(self):
        if self.path != "/api/generate":
            return self.send_error(404)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = json.loads(body["prompt"])
        routes = {"Train fare": "travel", "Software subscription": "software"}
        if (body["model"] != "llama3.2" or body["stream"] is not False
                or set(prompt) != {"description"} or prompt["description"] not in routes):
            return self.send_error(400)
        self.reply({"model": body["model"], "done": True, "done_reason": "stop",
                    "eval_count": 1, "prompt_eval_count": 1, "total_duration": 1000000,
                    "response": json.dumps({"tool": routes[prompt["description"]]})})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 11434), SimulatedOllama).serve_forever()
