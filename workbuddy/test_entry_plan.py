import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).parent / "skills" / "huoze-0209"))
from entry_plan import plan, verify


class EntryPlanTest(unittest.TestCase):
    def setUp(self):
        def control(key, kind, current="", **props):
            return {"key": key, "ref": f"visible-{key}", "kind": kind, "current": current,
                    "required": True, "visible": True, "editable": True, **props}

        self.snapshot = {
            "controls": [
                control("team", "select", options=["TEAM-1", "TEAM-10"]),
                control("contact", "text", "OLDOLD"),
                {**control("start", "date", calendar=True), "editable": False},
                {**control("marketing", "text", "system default"), "required": False},
            ],
            "evidence": {
                key: {"value": value, "source": "synthetic document p.1"}
                for key, value in {
                    "team": "TEAM-1", "contact": "SYNTHETIC-CONTACT",
                    "start": "2031-12-04", "marketing": "should not be written",
                }.items()
            },
            "expected_required": ["team", "contact", "start"],
        }

    def test_exact_option_replace_calendar_and_optional_skip(self):
        result = plan(self.snapshot)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["skipped_optional"], ["marketing"])
        self.assertEqual([action["operation"] for action in result["actions"]],
                         ["select_exact", "replace", "pick_date"])
        self.assertEqual([result["actions"][-1][key] for key in ("year", "month", "day")],
                         [2031, 12, 4])
        self.assertEqual(verify(result, dict(result["checks"]))["status"], "verified")
        bad = {**result["checks"], "team": "TEAM-10", "contact": "OLDOLD"}
        self.assertEqual(verify(result, bad),
                         {"status": "mismatch", "differences": ["team", "contact"]})

    def test_already_correct_value_is_read_back_without_writing(self):
        self.snapshot["controls"][0]["current"] = "TEAM-1"
        result = plan(self.snapshot)
        self.assertNotIn("team", [action["key"] for action in result["actions"]])
        self.assertIn("team", result["checks"])

    def test_collects_all_gaps_without_emitting_partial_actions(self):
        self.snapshot["controls"][0]["options"] = ["TEAM-10", "TEAM-100"]
        self.snapshot["evidence"]["contact"]["source"] = ""
        self.snapshot["evidence"]["start"]["value"] = "2031-02-29"
        self.snapshot["expected_required"].append("not_on_page")
        result = plan(self.snapshot)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["actions"], [])
        self.assertEqual([item["reason"] for item in result["problems"]],
                         ["required_control_not_observed", "option_not_unique",
                          "missing_sourced_value", "invalid_date"])
        self.assertEqual(verify(result, {})["status"], "blocked")

    def test_checks_duplicate_hidden_and_read_only_controls(self):
        team, contact, start, _ = self.snapshot["controls"]
        self.snapshot["controls"].append({**team, "required": False})
        contact["visible"] = False
        start["calendar"] = False
        result = plan(self.snapshot)
        self.assertEqual([item["reason"] for item in result["problems"]],
                         ["control_not_unique", "required_control_not_visible",
                          "different_read_only_value"])

    def test_option_string_is_not_a_list_of_exact_choices(self):
        self.snapshot["controls"][0]["options"] = "TEAM-10"
        result = plan(self.snapshot)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["problems"], [{"key": "team", "reason": "option_not_unique"}])

    def test_empty_or_malformed_snapshot_cannot_advance(self):
        for controls, reason in (
            ([], "no_required_controls_observed"),
            ([{"key": "team", "required": "true"}], "invalid_section_snapshot"),
        ):
            with self.subTest(controls=controls):
                result = plan({"controls": controls, "evidence": {}})
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["problems"], [{"reason": reason}])


if __name__ == "__main__":
    unittest.main()
