"""Strict adapter tests: no implicit execution or JSON repair."""
import json
import unittest
from io import BytesIO
from ai_bridge.inkwell_experiment import InkwellTransport, parse_proposal, ENDPOINT, BackendUnavailable
from portable.inkwell_probe import build_wsl_command, validate_cap

GOOD={"kind":"conversation","speech":"Yes, I hear you.","emotion":"cautious","goals":[]}
ACTION={"kind":"action","speech":"I'll pick it up.","emotion":"cautious",
        "goals":[{"action":"take","target":"flashlight","argument":""}]}

class Response(BytesIO):
    def __enter__(self):
        return self
    def __exit__(self,*args):
        self.close()

class InkwellTests(unittest.TestCase):
    def test_accept_exact_proposals(self):
        self.assertEqual(parse_proposal(json.dumps(GOOD),"stop"),GOOD)
        self.assertEqual(parse_proposal(json.dumps(ACTION),"stop"),ACTION)
    def test_malformed_or_contradictory_rejected(self):
        for content,finish in [
            (json.dumps(GOOD),"length"), ("", "stop"),
            ("json: "+json.dumps(GOOD),"stop"),
            ('{"kind":"conversation","kind":"action","speech":"Yes","emotion":"cautious","goals":[]}',"stop"),
            (json.dumps(dict(GOOD,goals=ACTION["goals"])),"stop"),
            (json.dumps(dict(ACTION,goals=[])),"stop"),
            (json.dumps(dict(GOOD,extra=1)),"stop"),
            (json.dumps(dict(GOOD,emotion="unknown")),"stop"),
            (json.dumps(dict(ACTION,goals=[{"action":"take","target":"radio","argument":""}])),"stop"),
            (json.dumps(dict(ACTION,goals=ACTION["goals"]*6)),"stop")]:
            with self.subTest(content=content,finish=finish):
                with self.assertRaises(ValueError):
                    parse_proposal(content,finish)
    def test_api_specific_fields(self):
        def opener(req,timeout):
            self.assertEqual(req.full_url,ENDPOINT)
            payload=json.loads(req.data)
            self.assertEqual(payload["reasoning_effort"],"none")
            self.assertNotIn("response_format",payload)
            self.assertIn("Exact allowed schema",payload["messages"][0]["content"])
            return Response(json.dumps({"choices":[{"message":{"content":json.dumps(GOOD)},"finish_reason":"stop"}]}).encode())
        transport=InkwellTransport(opener=opener)
        self.assertEqual(transport.plan_goals([{"role":"system","content":"Eli"},{"role":"user","content":"Hi"}]),GOOD)
    def test_transport_refuses_nonlocal_address(self):
        with self.assertRaises(ValueError):
            InkwellTransport(endpoint="https://example.com/v1/chat/completions")
    def test_transport_rejects_invalid_response(self):
        body={"choices":[{"message":{"content":"not JSON"},"finish_reason":"stop"}]}
        with self.assertRaises(BackendUnavailable):
            InkwellTransport(opener=lambda *a,**k:Response(json.dumps(body).encode())).plan_goals([{"role":"system","content":"Eli"}])
    def test_wsl_arguments_and_bounds(self):
        cmd=build_wsl_command("Ubuntu","/mnt/d/Game Folder/runtime/inkwell","/mnt/d/Game Folder/models/test.gguf",3584)
        self.assertEqual(cmd[:5],["wsl.exe","--distribution","Ubuntu","--exec","bash"])
        self.assertIn("/mnt/d/Game Folder/models/test.gguf",cmd)
        self.assertIn("3584",cmd)
        for cap in (0,6144,-1,"4096",True):
            with self.assertRaises(ValueError):
                validate_cap(cap)

if __name__=="__main__":
    unittest.main()
