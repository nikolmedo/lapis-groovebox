import http.client
import json
import unittest
from urllib.parse import quote

from groovebox import paths, web

from .support import silent_app, tone


class Panel(unittest.TestCase):
    def setUp(self):
        self.app = silent_app()
        self.addCleanup(self.app.close)
        server = web.start(self.app, 0, "127.0.0.1")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.cookie = ""

    def ask(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.app.web_port, timeout=20)
        self.addCleanup(connection.close)
        if isinstance(body, dict):
            body = json.dumps(body)
            headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, body, {
            "Cookie": self.cookie, **{k.replace("_", "-"): v for k, v in headers.items()}})
        answer = connection.getresponse()
        return answer, answer.read()

    def login(self):
        answer, _ = self.ask("POST", "/api/login", {"pin": self.app.pin})
        self.assertEqual(answer.status, 200)
        self.cookie = answer.getheader("Set-Cookie").split(";")[0]

    def test_nothing_works_without_the_code(self):
        for method, path in (("GET", "/api/files"), ("GET", "/api/events"), ("POST", "/api/do"),
                             ("GET", "/api/files/projects/a.json"),
                             ("PUT", "/api/upload/projects/a.json")):
            self.assertEqual(self.ask(method, path, {"do": "play"} if method != "GET" else None)
                             [0].status, 401, path)
        self.assertFalse(self.app.engine.playing)

    def test_guessing_the_code_is_slow(self):
        wrong = "000000" if self.app.pin != "000000" else "000001"
        answers = [self.ask("POST", "/api/login", {"pin": wrong})[0].status for _ in range(9)]
        self.assertEqual(answers, [403] * 8 + [429])
        self.assertEqual(self.ask("POST", "/api/login", {"pin": self.app.pin})[0].status, 429)

    def test_a_new_code_ends_the_sessions(self):
        self.login()
        self.assertEqual(self.ask("GET", "/api/files")[0].status, 200)
        self.app.do("new_pin")
        self.assertEqual(self.ask("GET", "/api/files")[0].status, 401)

    def test_commands(self):
        self.login()
        self.assertEqual(self.ask("POST", "/api/do", {"do": "bpm", "value": 123})[0].status, 200)
        self.assertEqual(self.app.project["bpm"], 123)
        for bad in ({"do": "bpm"}, {"do": "close"}, {"do": "play", "x": 1}, {"do": "load", "name": 3}):
            self.assertEqual(self.ask("POST", "/api/do", bad)[0].status, 400, bad)
        self.assertEqual(self.ask("POST", "/api/do", '{"do":"play"}',
                                  Content_Type="text/plain")[0].status, 415)

    def test_files_go_up_and_down(self):
        self.login()
        song = json.dumps(self.app.project).encode()
        _, body = self.ask("PUT", "/api/upload/projects/" + quote("Canción ñ.json"), song)
        name = json.loads(body)["name"]
        self.assertEqual(name, "Canción ñ.json")
        answer, body = self.ask("GET", "/api/files/projects/" + quote(name))
        self.assertEqual(json.loads(body)["name"], "Canción ñ")
        answer, body = self.ask("GET", "/api/files/projects/" + quote(name), Range="bytes=0-4")
        self.assertEqual((answer.status, len(body)), (206, 5))
        source = paths.DATA / "up.wav"
        tone(source)
        answer, body = self.ask("PUT", "/api/upload/samples/up.wav", source.read_bytes())
        self.assertEqual(answer.status, 200, body)
        self.assertEqual(self.ask("PUT", "/api/upload/samples/x.wav", b"not audio")[0].status, 400)

    def test_paths_outside_the_folders_are_refused(self):
        self.login()
        secret = paths.CONFIG / "config.json"
        self.assertTrue(secret.is_file())
        for path in ("projects/..%2f..%2fconfig%2fconfig.json", "projects/%2e%2e/x.json",
                     "../config/config.json", "projects/.hidden.json", "other/a.json"):
            self.assertEqual(self.ask("GET", "/api/files/" + path)[0].status, 404, path)

    def test_events_begin_with_the_state(self):
        self.login()
        connection = http.client.HTTPConnection("127.0.0.1", self.app.web_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/events", headers={"Cookie": self.cookie})
        answer = connection.getresponse()
        self.assertEqual(answer.readline(), b"event: state\n")
        state = json.loads(answer.readline()[6:])
        self.assertEqual(len(state["project"]["tracks"]), 8)
        self.assertNotIn(self.app.pin, json.dumps(state))
