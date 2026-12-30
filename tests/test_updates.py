import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardamom import updates  # noqa: E402
from cardamom.api import ApiError, Offline  # noqa: E402


class UpdatesTest(unittest.TestCase):
    def ask(self, tag, status=200):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.update(self.headers)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps({"tag_name": tag}).encode())

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.handle_request, daemon=True).start()
        try:
            with mock.patch.object(updates, "VERSION", "0.9.0"):
                return updates.newer_version(f"http://127.0.0.1:{server.server_port}/")
        finally:
            server.server_close()
            self.assertNotIn("Cookie", seen)

    def test_versions(self):
        for tag, expected in (("v0.10.0", "0.10.0"), ("1.0.0", "1.0.0"), ("v0.9.0", None), ("v0.8.9", None)):
            self.assertEqual(self.ask(tag), expected, tag)

    def test_trouble(self):
        for tag, status in (("nightly", 200), (None, 200), ("v1.0.0", 403), ("v1.0.0", 404)):
            with self.assertRaises(ApiError):
                self.ask(tag, status)
        with self.assertRaises(Offline):
            updates.newer_version("http://127.0.0.1:9/")


if __name__ == "__main__":
    unittest.main()
