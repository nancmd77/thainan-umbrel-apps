#!/usr/bin/env python3
"""1.0.5: reescrita de busca precisa chegar reparada mesmo com upstream que comprime."""
import gzip, json, os, socket, subprocess, sys, threading, time, unittest, urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from llmproxy import repair_completion_response, map_to_query_rewrite, decode_body

MODEL_TEXT = '{\n  "queries": [\n    "a",\n    "b"\n  ],\n  "date_range": null\n}'
SEEN = []


def completion(text):
    return {"id": "resp_x", "object": "chat.completion", "created": 1, "model": "gpt-6.2-sol",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}


class FakeUpstream(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        ae = self.headers.get("Accept-Encoding", "")
        SEEN.append(ae)
        is_tools = bool(body.get("tools"))
        text = "" if is_tools else MODEL_TEXT
        out = json.dumps(completion(text)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Vary", "Accept-Encoding")
        if "gzip" in ae:  # imita o CLIProxyAPI: comprime quando o cliente aceita
            out = gzip.compress(out)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


REWRITE_SYSTEM = "You are a search query rewriter. Rewrite the user's search query into alternative queries. Return JSON."


class TestUnit(unittest.TestCase):
    def test_map_date_range_null(self):
        m = map_to_query_rewrite(json.loads(MODEL_TEXT))
        self.assertEqual(m, {"queries": ["a", "b"], "hasTemporalQuery": False, "dateRange": {"start": None, "end": None}})

    def test_map_snake_dict(self):
        m = map_to_query_rewrite({"queries": ["x"], "date_range": {"start": "2026-12-01", "end": None}})
        self.assertEqual(m["dateRange"], {"start": "2026-12-01", "end": None})
        self.assertTrue(m["hasTemporalQuery"])

    def test_map_keeps_correct(self):
        ok = {"queries": ["q"], "hasTemporalQuery": True, "dateRange": {"start": "2026-01-01", "end": "2026-01-31"}}
        self.assertEqual(map_to_query_rewrite(ok), ok)

    def test_map_empty_strings_become_null(self):
        m = map_to_query_rewrite({"queries": ["q"], "dateRange": {"start": "", "end": ""}})
        self.assertEqual(m["dateRange"], {"start": None, "end": None})

    def test_repair_completion(self):
        r = repair_completion_response(completion(MODEL_TEXT), None, is_query_rewrite=True)
        c = json.loads(r["choices"][0]["message"]["content"])
        self.assertIn("dateRange", c); self.assertIn("hasTemporalQuery", c); self.assertNotIn("date_range", c)

    def test_decode(self):
        self.assertEqual(decode_body(gzip.compress(b"oi"), "gzip"), b"oi")
        self.assertEqual(decode_body(b"oi", ""), b"oi")
        self.assertIsNone(decode_body(b"xx", "weird"))


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.up_port = free_port(); cls.px_port = free_port()
        cls.up = ThreadingHTTPServer(("127.0.0.1", cls.up_port), FakeUpstream)
        threading.Thread(target=cls.up.serve_forever, daemon=True).start()
        env = dict(os.environ, TARGET_BASE_URL=f"http://127.0.0.1:{cls.up_port}", LISTEN_PORT=str(cls.px_port))
        cls.px = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "llmproxy.py")], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", cls.px_port), timeout=0.2).close(); break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.px.terminate(); cls.px.wait(5); cls.up.shutdown()

    def post(self, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.px_port}/v1/chat/completions",
                                     data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Accept-Encoding": "gzip, deflate, br, zstd"})
        r = urllib.request.urlopen(req, timeout=10)
        raw = r.read()
        return decode_body(raw, r.headers.get("Content-Encoding", "")), r.headers

    def test_rewrite_repaired(self):
        body, hdr = self.post({"model": "m", "response_format": {"type": "json_object"},
                               "messages": [{"role": "system", "content": REWRITE_SYSTEM},
                                            {"role": "user", "content": "Papaga SPEC"}]})
        self.assertEqual(SEEN[-1], "identity")
        content = json.loads(json.loads(body)["choices"][0]["message"]["content"])
        self.assertEqual(content["dateRange"], {"start": None, "end": None})
        self.assertIs(content["hasTemporalQuery"], False)
        self.assertEqual(content["queries"], ["a", "b"])
        self.assertIsNone(hdr.get("Content-Encoding"))

    def test_non_rewrite_untouched(self):
        # Pedido do agente de memoria (tools): segue igual a 1.0.4 (Accept-Encoding do cliente repassado).
        body, hdr = self.post({"model": "m", "tools": [{"type": "function", "function": {"name": "searchMemories", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}],
                               "messages": [{"role": "user", "content": "oi"}]})
        self.assertIn("gzip", SEEN[-1])
        self.assertEqual(hdr.get("Content-Encoding"), "gzip")
        self.assertEqual(json.loads(body)["choices"][0]["message"]["content"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
