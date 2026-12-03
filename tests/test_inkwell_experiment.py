"""Strict adapter tests: no implicit execution or JSON repair."""
import json
import unittest
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock
from io import BytesIO
from ai_bridge.inkwell_experiment import InkwellTransport, WslInferenceOpener, parse_proposal, ENDPOINT, BackendUnavailable
from portable.inkwell_probe import build_wsl_command, validate_cap, summarize_regression, summarize_samples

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
    def test_single_format_retry_preserves_request(self):
        calls=[]
        original=[{"role":"system","content":"Eli"},{"role":"user","content":"Can you see my radio?"}]
        def opener(req,timeout):
            payload=json.loads(req.data)
            calls.append(payload)
            content="I can't see your radio." if len(calls)==1 else json.dumps(GOOD)
            return Response(json.dumps({"choices":[{"message":{"content":content},"finish_reason":"stop"}]}).encode())
        self.assertEqual(InkwellTransport(opener=opener).plan_goals(original),GOOD)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[1]["messages"][-1],original[-1])
        self.assertIn("FORMAT CORRECTION",calls[1]["messages"][0]["content"])
        self.assertNotIn("I can't see your radio.",json.dumps(calls[1]))
        self.assertEqual(original[0]["content"],"Eli")

    def test_no_retry_on_contradiction_or_truncation(self):
        for content,finish in [(json.dumps(dict(GOOD,goals=ACTION["goals"])),"stop"),(json.dumps(GOOD),"length")]:
            calls=[]
            def opener(req,timeout):
                calls.append(req)
                return Response(json.dumps({"choices":[{"message":{"content":content},"finish_reason":finish}]}).encode())
            with self.assertRaises(BackendUnavailable):
                InkwellTransport(opener=opener).plan_goals([{"role":"system","content":"Eli"},{"role":"user","content":"Hello"}])
            self.assertEqual(len(calls),1)

    def test_retry_exhausted_does_not_salvage_text(self):
        calls=[]
        def opener(req,timeout):
            calls.append(req)
            return Response(json.dumps({"choices":[{"message":{"content":"plain speech"},"finish_reason":"stop"}]}).encode())
        with self.assertRaises(BackendUnavailable):
            InkwellTransport(opener=opener).plan_goals([{"role":"system","content":"Eli"},{"role":"user","content":"Hello"}])
        self.assertEqual(len(calls),2)

    def test_native_mode_requires_acknowledgement(self):
        calls=[]
        def opener(req,timeout):
            calls.append(json.loads(req.data))
            return Response(json.dumps({"choices":[{"message":{"content":json.dumps(GOOD)},"finish_reason":"stop"}]}).encode())
        with self.assertRaises(BackendUnavailable):
            InkwellTransport(opener=opener,native_grammar=True).plan_goals([{"role":"system","content":"Eli"}])
        self.assertEqual(len(calls),1)
        self.assertIs(calls[0]["tlc_goal_grammar"],True)

    def test_native_mode_accepts_acknowledged_valid_json(self):
        body={"tlc_goal_grammar":True,"choices":[{"message":{"content":json.dumps(GOOD)},"finish_reason":"stop"}]}
        self.assertEqual(InkwellTransport(opener=lambda *a,**k:Response(json.dumps(body).encode()),native_grammar=True).plan_goals([{"role":"system","content":"Eli"}]),GOOD)

    def test_wsl_direct_transport_preserves_native_grammar_and_request_privacy(self):
        body={"tlc_goal_grammar":True,"choices":[{"message":{"content":json.dumps(GOOD)},"finish_reason":"stop"}]}
        runner=Mock(return_value=SimpleNamespace(returncode=0,stdout=json.dumps(body).encode(),stderr=b""))
        opener=WslInferenceOpener("Ubuntu-22.04", runner=runner)
        transport=InkwellTransport(opener=opener,native_grammar=True)
        self.assertEqual(transport.plan_goals([{"role":"system","content":"Eli"},{"role":"user","content":"private test"}]),GOOD)
        args,kwargs=runner.call_args
        self.assertEqual(args[0][:5],["wsl.exe","--distribution","Ubuntu-22.04","--exec","/usr/bin/python3"])
        self.assertNotIn("private test", " ".join(args[0]))
        self.assertTrue(json.loads(kwargs["input"])["tlc_goal_grammar"])
        self.assertIn("private test",kwargs["input"].decode())
        self.assertGreater(kwargs["timeout"],300)

    def test_wsl_direct_transport_reports_timeout_and_does_not_retry(self):
        runner=Mock(side_effect=subprocess.TimeoutExpired("wsl.exe",420))
        transport=InkwellTransport(opener=WslInferenceOpener("Ubuntu", runner=runner),native_grammar=True)
        with self.assertRaises(BackendUnavailable) as caught:
            transport.plan_goals([{"role":"system","content":"Eli"},{"role":"user","content":"Hi"}])
        self.assertIn("inside WSL",str(caught.exception.__cause__))
        runner.assert_called_once()

    def test_wsl_direct_transport_rejects_unacknowledged_grammar(self):
        body={"choices":[{"message":{"content":json.dumps(GOOD)},"finish_reason":"stop"}]}
        runner=Mock(return_value=SimpleNamespace(returncode=0,stdout=json.dumps(body).encode(),stderr=b""))
        transport=InkwellTransport(opener=WslInferenceOpener("Ubuntu",runner=runner),native_grammar=True)
        with self.assertRaises(BackendUnavailable):
            transport.plan_goals([{"role":"system","content":"Eli"},{"role":"user","content":"Hi"}])

    def test_probe_rejects_missing_or_failed_regression(self):
        rows=[{"case":str(i),"exact_plan":True,"usable":True,"elapsed_ms":i*1000} for i in range(7)]
        report={"profile":"inkwell_grammar","partial":False,"results":rows}
        self.assertTrue(summarize_regression(report,"smoke")["structural_pass"])
        self.assertFalse(summarize_regression(dict(report,partial=True),"smoke")["structural_pass"])
        self.assertFalse(summarize_regression(dict(report,results=rows[:-1]),"smoke")["structural_pass"])
        self.assertFalse(summarize_regression(dict(report,profile="inkwell"),"smoke")["structural_pass"])
        rows[0]["exact_plan"]=False
        self.assertFalse(summarize_regression(report,"smoke")["structural_pass"])
        rows[0]["exact_plan"]=True
        rows[0]["case"]=rows[1]["case"]
        self.assertFalse(summarize_regression(report,"smoke")["structural_pass"])

    def test_probe_peak_sampled_memory(self):
        a={"index":0,"total_mib":6144,"used_mib":1000,"free_mib":5144}
        b=dict(a,used_mib=5000,free_mib=1144)
        c=dict(a,used_mib=3000,free_mib=3144)
        result=summarize_samples([{"devices":[row]} for row in (a,b,c)])
        self.assertEqual(result[0]["peak_sampled_used_mib"],5000)
        self.assertEqual(result[0]["minimum_sampled_free_mib"],1144)
        self.assertEqual(summarize_samples([]),{})

    def test_wsl_arguments_and_bounds(self):
        cmd=build_wsl_command("Ubuntu","/mnt/d/Game Folder/runtime/inkwell","/mnt/d/Game Folder/models/test.gguf",3584)
        self.assertIn("INKWELL_NO_PREFILL=1", cmd[6])
        self.assertIn("RUST_BACKTRACE=1", cmd[6])
        self.assertNotIn("INKWELL_PREFILL_CHUNK=1024", cmd[6])
        self.assertEqual(cmd[:5],["wsl.exe","--distribution","Ubuntu","--exec","bash"])
        self.assertIn("/mnt/d/Game Folder/models/test.gguf",cmd)
        self.assertIn("3584",cmd)
        for cap in (0,6144,-1,"4096",True):
            with self.assertRaises(ValueError):
                validate_cap(cap)

if __name__=="__main__":
    unittest.main()
