import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from src import api
from src.store import Notes, StoreUnavailable


def request(data, content_type="application/json"):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return api.handle("POST", "/notes", {
        "wsgi.input": io.BytesIO(raw), "CONTENT_TYPE": content_type, "CONTENT_LENGTH": str(len(raw))
    })


class NotesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name + "/notes.db"
        swap = patch.object(api, "notes", Notes(sqlite_path=self.path))
        swap.start()
        self.addCleanup(swap.stop)

    def test_roundtrip(self):
        self.assertEqual(api.handle("GET", "/notes", {}), (200, []))
        text = "Заметка ' о проверке SQL"
        self.assertEqual(request({"text": f" {text} "}), (201, {"id": 1, "text": text}))
        self.assertEqual(Notes(sqlite_path=self.path).recent(), [{"id": 1, "text": text}])

    def test_invalid_notes(self):
        for bad in [{}, {"text": False}, None, [], {"text": "  "}, {"text": "x"*501}, {"text": 1},
                    {"text": "\x00"}, {"text": "\ud800"}, b"not-json", b"", b"\xff"]:
            with self.subTest(bad=bad):
                self.assertEqual(request(bad)[0], 400)
        self.assertEqual(request(b"x"*16385)[0], 413)
        self.assertEqual(request({}, "text/plain")[0], 415)
        self.assertEqual(api.notes.recent(), [])

    def test_parallel_notes(self):
        with ThreadPoolExecutor(4) as pool:
            responses = list(pool.map(lambda i: request({"text": str(i)}), range(12)))
        self.assertEqual([status for status, _ in responses], [201]*12)
        self.assertEqual([n["id"] for n in api.notes.recent()], list(range(12, 0, -1)))

    def test_probes(self):
        self.assertEqual(api.handle("GET", "/readyz", {})[0], 200)
        with patch.object(api.notes, "ready", side_effect=StoreUnavailable):
            self.assertEqual(api.handle("GET", "/healthz", {})[0], 200)
            self.assertEqual(api.handle("GET", "/readyz", {})[0], 503)

    def test_routing(self):
        self.assertEqual(api.handle("PUT", "/notes", {})[0], 405)
        self.assertEqual(api.handle("POST", "/healthz", {})[0], 405)
        self.assertEqual(api.handle("GET", "/missing", {})[0], 404)
