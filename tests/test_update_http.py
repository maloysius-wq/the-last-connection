"""The update button's bridge only accepts explicitly confirmed local actions."""
import json
from threading import Thread
import unittest
from http.server import ThreadingHTTPServer
from urllib import request, error

from ai_bridge.server import create_handler


class UpdateProvider:
    def __init__(self):
        self.checked = 0
        self.queued = []
    def check(self):
        self.checked += 1
        return {"available": True, "latest": "portable-" + "1"*40,
                "current": "legacy", "title": "Game update", "size": 123}
    def queue(self, tag):
        self.queued.append(tag)
        return {"ok": True}


class TestUpdateHTTP(unittest.TestCase):
    def setUp(self):
        self.provider = UpdateProvider()
        self.dialogue_selections = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0),
            create_handler(None, "llama.cpp", updater=self.provider,
                dialogue_request=self.queue_dialogue,
                runtime_status=lambda: {"state":"ready", "model_filename":"Inkling-test.gguf", "acceleration":"inkwell-cuda-wsl"}))
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_port

    def queue_dialogue(self, selection):
        self.dialogue_selections.append(selection)
        return {"ok": True}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_check_only_does_not_queue_install(self):
        with request.urlopen(self.base+"/api/update/check") as res:
            state = json.load(res)
        self.assertTrue(state["available"])
        self.assertEqual(self.provider.checked, 1)
        self.assertEqual(self.provider.queued, [])

    def test_install_requires_explicit_confirm_and_custom_header(self):
        tag = "portable-" + "1" * 40
        for headers, body in [({}, {"tag": tag, "confirm": True}),
                              ({"X-TLC-Update": "1"}, {"tag": tag, "confirm": False})]:
            req = request.Request(self.base+"/api/update/request", data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json", **headers}, method="POST")
            with self.assertRaises(error.HTTPError) as err:
                request.urlopen(req)
            self.assertEqual(err.exception.code, 403)
        self.assertEqual(self.provider.queued, [])
        req = request.Request(self.base+"/api/update/request", data=json.dumps({"tag": tag, "confirm": True}).encode(),
            headers={"Content-Type": "application/json", "X-TLC-Update": "1"}, method="POST")
        with request.urlopen(req) as res:
            self.assertTrue(json.load(res)["ok"])
        self.assertEqual(self.provider.queued, [tag])

    def test_health_reports_actual_model_filename(self):
        with request.urlopen(self.base+"/api/health") as res:
            data = json.load(res)
        self.assertEqual(data["model"], "Inkling-test.gguf")
        self.assertEqual(data["dialogue_runtime"]["acceleration"], "inkwell-cuda-wsl")

    def test_dialogue_switch_requires_confirmation_header_and_known_selection(self):
        for header, payload, expected in [
            ({}, {"confirm":True,"selection":"inkwell"}, 403),
            ({"X-TLC-Dialogue":"1"}, {"confirm":False,"selection":"inkwell"}, 403),
            ({"X-TLC-Dialogue":"1"}, {"confirm":True,"selection":"arbitrary"}, 400),
        ]:
            req = request.Request(self.base+"/api/dialogue/select", data=json.dumps(payload).encode(),
                headers={"Content-Type":"application/json", **header}, method="POST")
            with self.assertRaises(error.HTTPError) as caught:
                request.urlopen(req)
            self.assertEqual(caught.exception.code, expected)
        self.assertEqual(self.dialogue_selections, [])
        req = request.Request(self.base+"/api/dialogue/select",
            data=json.dumps({"confirm":True,"selection":"inkwell"}).encode(),
            headers={"Content-Type":"application/json","X-TLC-Dialogue":"1"}, method="POST")
        with request.urlopen(req) as res:
            self.assertTrue(json.load(res)["ok"])
        self.assertEqual(self.dialogue_selections, ["inkwell"])


if __name__ == "__main__":
    unittest.main()
