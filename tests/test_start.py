"""Spustenie, keď na porte už niečo beží: rovnaká verzia, staršia verzia, rozrobená práca alebo cudzí program."""
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from helpers import AppTest

from app import __version__, main


class Running(BaseHTTPRequestHandler):
    status, busy, stopped = {"job": None, "upload": {}, "stats": {}}, False, False

    def log_message(self, *_):
        pass

    def reply(self, code, body):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        self.reply(200, self.status)

    def do_POST(self):
        allowed = self.path == "/api/shutdown" and self.headers["Origin"] == f"http://127.0.0.1:{self.server.server_port}"
        self.reply(200 if allowed and not self.busy else 409, {})
        if allowed and not self.busy:
            type(self).stopped = True
            threading.Thread(target=lambda: (self.server.shutdown(), self.server.server_close()), daemon=True).start()


class StartTest(AppTest):
    def begin(self, **state):
        """Spustí aplikáciu vedľa bežiacej. Vráti, či sa otvoril prehliadač a či sa naozaj spustil vlastný server."""
        handler = type("Old", (Running,), {"stopped": False, **state})
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        self.handler = handler
        with patch.object(main, "PORT", server.server_port), patch.object(main.webbrowser, "open") as browser, \
                patch.object(main.uvicorn, "Server") as own, patch.object(main.sys, "argv", ["main"]):
            own.return_value.started = True
            try:
                main.main()
                return browser.called, own.called
            finally:
                for listener in own.return_value.run.call_args_list:
                    listener.kwargs["sockets"][0].close()

    def test_same_version_only_opens_the_window(self):
        self.assertEqual(self.begin(status={**Running.status, "version": __version__}), (True, False))
        self.assertFalse(self.handler.stopped)

    def test_older_version_is_replaced(self):
        self.assertTrue(self.begin()[1])
        self.assertTrue(self.handler.stopped)

    def test_older_version_at_work_is_left_running(self):
        with self.assertRaisesRegex(SystemExit, "staršia verzia 1.0.0"):
            self.begin(busy=True)
        self.assertFalse(self.handler.stopped)

    def test_foreign_program_is_not_touched(self):
        with self.assertRaisesRegex(SystemExit, "Port .* nie je dostupný"):
            self.begin(status={"ahoj": 1})
        self.assertFalse(self.handler.stopped)

    def test_free_port(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with patch.object(main, "PORT", port):
            listener = main._bind()
            self.assertIsNone(main._bind())
            listener.close()


if __name__ == "__main__":
    unittest.main()
