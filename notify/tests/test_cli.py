"""Stdlib-only tests: python3 -m unittest discover -s tests (pytest also works)."""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar
from unittest import mock

from bifrost_notify import cli


class BuildTests(unittest.TestCase):
    def test_fields(self):
        payload = cli.build(
            "Imagen desplegada.", title="tt 1.7.0 desplegado", project="tt", host="h"
        )
        self.assertEqual(
            payload,
            {
                "title": "tt 1.7.0 desplegado",
                "status": "ok",
                "category": "agent",
                "body": "Imagen desplegada.",
                "project": "tt",
                "host": "h",
            },
        )

    def test_fits_the_hub(self):
        payload = cli.build("x" * 5000, title="a\nb " + "y" * 300, context=False)
        self.assertNotIn("\n", payload["title"])
        self.assertEqual(len(payload["title"]), cli.TITLE_MAX)
        self.assertEqual(len(payload["body"]), cli.BODY_MAX)
        self.assertNotIn("project", payload)

    def test_default_title_and_bad_status(self):
        self.assertEqual(cli.build(status="ask", context=False)["title"], "Your answer is needed")
        with self.assertRaises(cli.NotifyError):
            cli.build("x", status="nope")


class ConfigTests(unittest.TestCase):
    def test_env_wins_then_file(self):
        self.assertEqual(
            cli.load_config({"BIFROST_URL": "https://h/", "BIFROST_NOTIFY_TOKEN": "bfp_x"}),
            ("https://h", "bfp_x"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notify.env"
            path.write_text("BIFROST_URL=https://f\nBIFROST_NOTIFY_TOKEN='bfp_f'\n")
            self.assertEqual(
                cli.load_config({"BIFROST_NOTIFY_ENV": str(path)}), ("https://f", "bfp_f")
            )

    def test_missing_names_what(self):
        with (
            mock.patch.object(cli, "CONFIG_FILE", "/nonexistent/notify.env"),
            self.assertRaises(cli.NotifyError) as caught,
        ):
            cli.load_config({"BIFROST_URL": "https://h"})
        self.assertIn("BIFROST_NOTIFY_TOKEN", str(caught.exception))
        self.assertNotIn("BIFROST_URL,", str(caught.exception))


class _Hub(BaseHTTPRequestHandler):
    seen: ClassVar[list] = []
    answer = 201

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Hub.seen.append((self.path, dict(self.headers), body))
        self.send_response(_Hub.answer)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id": 42, "url": "https://h/inbox/42"}')

    def log_message(self, *args):
        pass


class SendTests(unittest.TestCase):
    def setUp(self):
        _Hub.seen, _Hub.answer = [], 201
        self.server = HTTPServer(("127.0.0.1", 0), _Hub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()

    def test_posts_to_notify_with_the_token(self):
        answer = cli.send(self.url, "bfp_t", {"title": "x", "status": "ok"}, key="k1")
        self.assertEqual(answer["id"], 42)
        path, headers, body = _Hub.seen[0]
        self.assertEqual(path, "/api/v1/notify")
        self.assertEqual(headers["Authorization"], "Bearer bfp_t")
        self.assertEqual(headers["Idempotency-Key"], "k1")
        self.assertEqual(body, {"title": "x", "status": "ok"})

    def test_refusals_are_explained(self):
        _Hub.answer = 401
        with self.assertRaises(cli.NotifyError) as caught:
            cli.send(self.url, "bfp_bad", {"title": "x"})
        self.assertIn("token", str(caught.exception))

    def test_main_end_to_end(self):
        env = {"BIFROST_URL": self.url, "BIFROST_NOTIFY_TOKEN": "bfp_t"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            code = cli.main(["-s", "fail", "-t", "Tests rotos", "-p", "p", "-H", "h", "boom"])
        self.assertEqual(code, 0)
        self.assertIn("https://h/inbox/42", out.getvalue())
        self.assertEqual(_Hub.seen[0][2]["status"], "fail")


class MainTests(unittest.TestCase):
    def test_nothing_to_send(self):
        err = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("")), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main([]), 2)

    def test_dry_run_prints_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--dry-run", "--no-context", "-t", "T", "B"]), 0)
        self.assertEqual(json.loads(out.getvalue())["body"], "B")


if __name__ == "__main__":
    unittest.main()
