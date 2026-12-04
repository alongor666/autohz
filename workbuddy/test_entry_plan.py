import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parent / "skills" / "huoze-0209"))
from entry_plan import plan, readiness, verify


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

    def test_required_alternative_uses_sourced_editable_date(self):
        team, contact, start, optional = self.snapshot["controls"]
        start.update(required=False, editable=True)
        self.snapshot["expected_required"] = ["team", "contact"]
        self.snapshot["required_one_of"] = [["start", "marketing"]]
        self.snapshot["evidence"].pop("marketing")
        planned = plan(self.snapshot)
        self.assertEqual(planned["status"], "ready")
        self.assertEqual(planned["actions"][-1], {
            "key": "start", "ref": "visible-start", "operation": "replace", "value": "2031-12-04",
        })
        self.assertEqual(planned["skipped_optional"], ["marketing"])
        self.snapshot["evidence"].pop("start")
        blocked = plan(self.snapshot)
        self.assertEqual(blocked["problems"], [
            {"keys": ["start", "marketing"], "reason": "conditional_required_missing"},
        ])
        self.assertEqual(blocked["actions"], [])

    def test_required_alternative_preserves_already_verified_member(self):
        _, _, start, optional = self.snapshot["controls"]
        start["required"] = False
        self.snapshot["expected_required"].remove("start")
        self.snapshot["required_one_of"] = [["start", "marketing"]]
        self.snapshot["evidence"]["marketing"]["value"] = optional["current"]
        planned = plan(self.snapshot)
        self.assertEqual(planned["checks"]["marketing"], "system default")
        self.assertEqual(planned["skipped_optional"], ["start"])
        self.assertNotIn("marketing", [action["key"] for action in planned["actions"]])

    def test_required_alternative_falls_back_from_unusable_first_choice(self):
        start = self.snapshot["controls"][2]
        start.update(required=False, calendar=False)
        self.snapshot["expected_required"].remove("start")
        self.snapshot["required_one_of"] = [["start", "marketing"]]
        result = plan(self.snapshot)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["actions"][-1]["key"], "marketing")
        self.assertEqual(result["skipped_optional"], ["start"])


class ReadinessTest(unittest.TestCase):
    def setUp(self):
        self.contract = {"version": "synthetic-v1", "before_save": ["team"], "after_save": ["rate", "vehicle"]}
        self.evidence = {
            "contract_version": "synthetic-v1",
            "fields": {
                key: {"status": "verified", "value": "example", "source": "synthetic document p.1"}
                for key in ("team", "rate", "vehicle")
            },
        }

    def test_missing_after_save_and_conflict_are_reported_together(self):
        self.evidence["fields"]["team"]["status"] = "conflict"
        del self.evidence["fields"]["rate"]
        result = readiness(self.contract, self.evidence)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["problems"], [
            {"key": "team", "reason": "conflict"},
            {"key": "rate", "reason": "missing_sourced_value"},
        ])

    def test_pending_system_fields_are_grouped_by_when_they_can_be_checked(self):
        for key in ("team", "vehicle"):
            self.evidence["fields"][key].update(status="pending_system", system_check="Read unique system option")
        first = readiness(self.contract, self.evidence)
        self.assertEqual(first["status"], "pending_before_save")
        self.assertEqual(first["pending_system"], {"before_save": ["team"], "after_save": ["vehicle"]})
        self.evidence["fields"]["team"]["status"] = "verified"
        second = readiness(self.contract, self.evidence)
        self.assertEqual(second["status"], "evidence_complete")
        self.assertEqual(second["pending_system"]["after_save"], ["vehicle"])

    def test_pending_requires_source_value_and_concrete_readback(self):
        self.evidence["fields"]["team"]["source"] = ""
        self.evidence["fields"]["vehicle"]["status"] = "pending_system"
        result = readiness(self.contract, self.evidence)
        self.assertEqual(result["problems"], [
            {"key": "team", "reason": "missing_sourced_value"},
            {"key": "vehicle", "reason": "missing_system_check"},
        ])

    def test_wrong_contract_version_and_duplicate_required_keys_fail_closed(self):
        self.evidence["contract_version"] = "synthetic-old"
        self.assertEqual(readiness(self.contract, self.evidence)["problems"],
                         [{"reason": "evidence_contract_mismatch"}])
        self.contract["after_save"].append("team")
        self.assertEqual(readiness(self.contract, self.evidence)["problems"],
                         [{"reason": "duplicate_required_field"}])

    def test_empty_later_stage_cannot_bypass_document_checks(self):
        self.contract["after_save"] = []
        self.assertEqual(readiness(self.contract, self.evidence),
                         {"status": "blocked", "problems": [{"reason": "invalid_required_field_contract"}]})

    def test_cli_does_not_exit_success_when_evidence_is_missing(self):
        with TemporaryDirectory() as directory:
            contract = Path(directory) / "contract.json"
            evidence = Path(directory) / "evidence.json"
            contract.write_text(json.dumps(self.contract), encoding="utf-8")
            del self.evidence["fields"]["rate"]
            evidence.write_text(json.dumps(self.evidence), encoding="utf-8")
            command = [sys.executable, str(Path(__file__).parent / "skills/huoze-0209/entry_plan.py"),
                       "readiness", str(evidence), "--contract", str(contract)]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)["status"], "blocked")
            no_rules = subprocess.run(command[:-2], capture_output=True, text=True, check=False)
            self.assertEqual(no_rules.returncode, 2)
            self.assertIn("--contract", no_rules.stderr)


if __name__ == "__main__":
    unittest.main()
