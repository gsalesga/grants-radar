import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from grants_radar.schema import SCHEMA_NAMES, load_schema, validate, validate_records

GOOD_EVAL = {"grant_id": "BDNS-000001", "eligibility": 100, "interest": 60, "urgency": 100, "effort": 20,
             "score": 86, "decision": "pursue", "reasons": [], "reviewer": "ai", "evaluated_on": "2026-03-02",
             "grant_sha256": "a" * 64}


class SchemaTest(unittest.TestCase):
    def test_all_schemas_load(self):
        for name in SCHEMA_NAMES:
            schema = load_schema(name)
            self.assertEqual(schema["type"], "object")
            self.assertIn("required", schema)

    def test_valid_evaluation(self):
        self.assertEqual(validate(GOOD_EVAL, load_schema("evaluation")), [])

    def test_errors_are_reported(self):
        bad = dict(GOOD_EVAL, score=101, decision="maybe", evaluated_on="02/03/2026", extra=1, grant_sha256="xyz")
        del bad["reasons"]
        errors = validate(bad, load_schema("evaluation"))
        joined = "\n".join(errors)
        for fragment in ("above maximum", "not in", "not an ISO date", "unexpected property 'extra'",
                         "missing required property 'reasons'", "does not match"):
            self.assertIn(fragment, joined)

    def test_type_unions_and_booleans(self):
        self.assertEqual(validate(None, {"type": ["string", "null"]}), [])
        self.assertTrue(validate(True, {"type": "integer"}))
        self.assertTrue(validate([1, 1], {"type": "array", "uniqueItems": True}))
        self.assertEqual(validate({"a": 1}, {"type": "object", "additionalProperties": {"type": "integer"}}), [])

    def test_validate_records(self):
        self.assertEqual(validate_records([GOOD_EVAL], "evaluation", "evaluations"), [])
        self.assertTrue(validate_records({"not": "a list"}, "evaluation", "evaluations"))
        errors = validate_records([dict(GOOD_EVAL, grant_id="REAL-1")], "evaluation", "evaluations")
        self.assertTrue(errors[0].startswith("evaluations[0].grant_id"))


if __name__ == "__main__":
    unittest.main()
