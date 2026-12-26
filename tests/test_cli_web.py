import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langbridge.cli import main
from langbridge.web import make_server

C_SRC = 'int main(void) { printf("hi\\n"); return 0; }'


class TestCli(unittest.TestCase):
    def test_file_to_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "hello.c"
            src.write_text(C_SRC, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main([str(src), "--to", "python"])
        self.assertEqual(code, 0)
        self.assertIn('print("hi")', out.getvalue())

    def test_stdin_to_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "out.js"
            with mock.patch("sys.stdin", io.StringIO("print(1 + 2)\n")):
                code = main(["-", "--from", "python", "--to", "javascript",
                             "-o", str(dst)])
            self.assertEqual(code, 0)
            self.assertIn("console.log(1 + 2);", dst.read_text(encoding="utf-8"))

    def test_missing_file_returns_2(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["/nonexistent/nope.c", "--to", "python"])
        self.assertEqual(code, 2)

    def test_parse_error_returns_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "bad.py"
            src.write_text("def broken(:\n", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                code = main([str(src), "--to", "c"])
        self.assertEqual(code, 1)
        self.assertIn("error:", err.getvalue())


class TestWeb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}",
                                    timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post(self, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/convert",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_index_page_has_drop_zone(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("LangBridge", body)
        self.assertIn('id="drop"', body)

    def test_convert_endpoint(self):
        status, data = self._post({"code": C_SRC, "from": "auto",
                                   "filename": "hello.c", "to": "python"})
        self.assertEqual(status, 200)
        self.assertIn('print("hi")', data["code"])
        self.assertEqual(data["source_language"], "c")

    def test_convert_endpoint_error(self):
        status, data = self._post({"code": "def broken(:", "from": "python",
                                   "to": "c"})
        self.assertEqual(status, 400)
        self.assertIn("error", data)


if __name__ == "__main__":
    unittest.main()
