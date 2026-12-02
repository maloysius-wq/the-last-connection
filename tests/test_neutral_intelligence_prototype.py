"""Contract checks for the isolated neutral intelligence prototype."""
import unittest
from ai_bridge.neutral_intelligence import native_history, NEUTRAL_ACTION, NEUTRAL_SCENE
from tools.replay_neutral_intelligence import CONTINUOUS

class IntelligencePrototypeTests(unittest.TestCase):
    def test_native_speaker_ownership(self):
        rows=[{"speaker":"Operator","line":"I have a radio."},
              {"speaker":"Eli","line":"I have a flashlight."},
              {"speaker":"Eli","line":"It is off."}]
        self.assertEqual(native_history(rows,"Turn it on."),[
            {"role":"user","content":"I have a radio."},
            {"role":"assistant","content":"I have a flashlight.\nIt is off."},
            {"role":"user","content":"Turn it on."}])
    def test_assistant_first_is_marked_not_fabricated(self):
        result=native_history([{"speaker":"Eli","line":"I suggested it."}],"Why?")
        self.assertIn("unavailable",result[0]["content"])
        self.assertEqual(result[1],{"role":"assistant","content":"I suggested it."})
        self.assertEqual(result[-1],{"role":"user","content":"Why?"})
    def test_preserves_action_requirements(self):
        self.assertIn("NEVER substitute",NEUTRAL_ACTION)
        self.assertIn("Never guess",NEUTRAL_ACTION)
        self.assertNotIn("frightened, guarded person",NEUTRAL_ACTION)
        self.assertIn("goals=[]",NEUTRAL_SCENE)
    def test_continuous_oracle(self):
        self.assertEqual(len(CONTINUOUS),24)
        self.assertEqual([p for _,p,_ in CONTINUOUS if p],[
            [["take","flashlight",""]],[["use","flashlight","on"]],[["use","flashlight","off"]]])
        self.assertIn("name",CONTINUOUS[20][0])

if __name__=="__main__":
    unittest.main()
