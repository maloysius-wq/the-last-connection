"""Contract and routing tests for the experimental separated comprehension path."""
import json
import unittest
from ai_bridge.third_person_comprehension import (
    ANALYSIS_SCHEMA, SPEECH_SCHEMA, ThirdPersonBackend,
    build_analysis_input, validate_analysis, writer_input,
)

def context():
    return {"latest_line":{"speaker":"Operator","line":"What did I find at my desk?"},
            "Eli_room":{"objects":{},"inventory":[],"conditions":{"flashlight_on":False}},
            "recent_dialogue":[{"speaker":"Operator","line":"I found a note at my desk."},
                               {"speaker":"Eli","line":"I can see a desk in my room."}],
            "operator_identity":{"eli_name":"Eli","remote_person_reported_name":"Alex"}}

class ThirdPersonTests(unittest.TestCase):
    def test_evidence_preserves_authorship(self):
        supplied=build_analysis_input(context())
        row=next(r for r in supplied["sources"] if r["content"]=="I found a note at my desk.")
        self.assertEqual((row["author"],row["basis"]),("Operator","operator_report"))
        self.assertEqual(supplied["latest_message"]["author"],"Operator")
    def test_writer_receives_interpretation_not_raw_transcript(self):
        supplied=build_analysis_input(context())
        row=next(r for r in supplied["sources"] if r["content"]=="I found a note at my desk.")
        plan={"intent":"conversation","focus":"Operator","meaning":"Operator asks what Operator found.",
              "claims":[{"subject":"Operator","basis":"operator_report","evidence_id":row["id"],"statement":"Operator reported finding a note."}],
              "answer":"Operator said that Operator found a note at Operator's desk."}
        self.assertEqual(validate_analysis(plan,supplied),plan)
        data=writer_input(plan)
        self.assertNotIn("I found a note at my desk.",json.dumps(data))
        self.assertNotIn("evidence_id",data["claims"][0])
        plan["claims"][0]["basis"]="engine"
        with self.assertRaises(ValueError):
            validate_analysis(plan,supplied)
    def test_writer_cannot_authorize_physical_goals(self):
        class Stub(ThirdPersonBackend):
            def _structured(self,system,supplied,schema,max_tokens):
                if schema==ANALYSIS_SCHEMA:
                    return {"intent":"conversation","focus":"Operator","meaning":"Operator asks about earlier words.",
                            "claims":[],"answer":"Operator reported a note."}
                self.assert_schema=schema
                return {"speech":"You said you found a note."}
        backend=Stub()
        result=backend._scene_proposal([{"role":"system","content":""},{"role":"user","content":json.dumps(context())}])
        self.assertEqual(result["goals"],[])
        self.assertEqual(result["speech"],"You said you found a note.")
        self.assertEqual(backend.assert_schema,SPEECH_SCHEMA)
    def test_action_analysis_does_not_create_plan(self):
        class Stub(ThirdPersonBackend):
            def _structured(self,system,supplied,schema,max_tokens):
                return {"intent":"action","focus":"Eli","meaning":"Operator asks Eli to move.",
                        "claims":[],"answer":"Independent physical planner required."}
        result=Stub()._scene_proposal([{"role":"system","content":""},{"role":"user","content":json.dumps(context())}])
        self.assertEqual(result["kind"],"action")
        self.assertEqual(result["goals"],[])
    def test_unknown_evidence_rejected(self):
        plan={"intent":"conversation","focus":"Eli","meaning":"Question about Eli.","answer":"Eli recalls nothing.",
              "claims":[{"subject":"Eli","basis":"engine","evidence_id":"absent","statement":"Eli knows something."}]}
        with self.assertRaises(ValueError):
            validate_analysis(plan,build_analysis_input(context()))

if __name__=="__main__":
    unittest.main()
