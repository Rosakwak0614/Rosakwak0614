import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "src" / "classify_sync.py"
spec = importlib.util.spec_from_file_location("public_classifier", SOURCE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def response(**changes):
    import json
    result = {
        "priority_level": "Medium",
        "topics_tagged": ["maintenance"],
        "exception_flagged": False,
        "confidence": 0.75,
    }
    result.update(changes)
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}]}


class PublicClassifierTests(unittest.TestCase):
    def test_schema_semantics_reject_invalid_labels(self):
        with self.assertRaises(ValueError):
            module.parse_model_result(response(priority_level="Critical"))

    def test_boolean_is_not_a_confidence_number(self):
        with self.assertRaises(ValueError):
            module.parse_model_result(response(confidence=True))

    def test_routine_exclusive_and_topics_deduplicated(self):
        result = module.parse_model_result(response(topics_tagged=["routine", "maintenance", "maintenance"]))
        self.assertEqual(result["topics_tagged"], ["maintenance"])

    def test_original_host_mapping_removed(self):
        self.assertEqual(module.HOST_BY_PROFILE, {})

    def test_known_automated_access_message_is_collapsed(self):
        messages = [{"content": "Here is your access code: 0000", "inbound": False, "timestamp": "2026-01-10T10:00:00Z"}]
        text, count, truncated = module.conversation_text({}, messages, 20000, [])
        self.assertNotIn("0000", text)
        self.assertIn("[automated message:", text)
        self.assertEqual(count, 1)
        self.assertFalse(truncated)


if __name__ == "__main__":
    unittest.main()
