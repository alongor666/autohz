"""Plan one form section from observed controls and documented values."""

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path


KINDS = {"text", "select", "date"}


def as_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return parsed


def plan(snapshot):
    """Return fill operations only when the entire observed section can proceed."""
    if not isinstance(snapshot, dict):
        snapshot = {}
    controls = snapshot.get("controls")
    evidence = snapshot.get("evidence")
    required_keys = snapshot.get("expected_required", [])
    if not (
        isinstance(controls, list)
        and isinstance(evidence, dict)
        and isinstance(required_keys, list)
        and all(isinstance(key, str) and key.strip() for key in required_keys)
        and all(isinstance(control, dict)
                and isinstance(control.get("key"), str)
                and control["key"].strip()
                and isinstance(control.get("required"), bool)
                for control in controls)
    ):
        return {
            "status": "blocked", "actions": [], "checks": {}, "skipped_optional": [],
            "problems": [{"reason": "invalid_section_snapshot"}],
        }
    required = [control for control in controls if control["required"] is True]
    counts = Counter(control["key"] for control in controls)
    references = Counter(control["ref"] for control in controls
                         if isinstance(control.get("ref"), str) and control["ref"].strip())
    problems = [
        {"key": key, "reason": "required_control_not_observed"}
        for key in dict.fromkeys(required_keys)
        if key not in {control["key"] for control in required}
    ]
    actions = []
    checks = {}
    skipped = sorted({control["key"] for control in controls if control["required"] is False})
    if not required and not problems:
        problems.append({"reason": "no_required_controls_observed"})

    for control in required:
        key = control["key"]
        ref = control.get("ref")
        reason = None
        result = evidence.get(key)
        if counts[key] != 1 or not isinstance(ref, str) or references[ref] != 1:
            reason = "control_not_unique"
        elif control.get("visible") is not True:
            reason = "required_control_not_visible"
        elif not (
            isinstance(result, dict)
            and isinstance(result.get("value"), str)
            and result["value"].strip()
            and isinstance(result.get("source"), str)
            and result["source"].strip()
        ):
            reason = "missing_sourced_value"
        else:
            value = result["value"]
            kind = control.get("kind")
            current = control.get("current")
            # A read-only date text box can still have an enabled calendar.
            editable = control.get("editable") is True
            calendar = kind == "date" and control.get("calendar") is True
            if not isinstance(kind, str) or kind not in KINDS:
                reason = "unsupported_control"
            elif kind == "date":
                try:
                    target = as_date(value)
                except ValueError:
                    reason = "invalid_date"
            if reason is None and current != value:
                if not (editable or calendar):
                    reason = "different_read_only_value"
                elif kind == "select":
                    options = control.get("options")
                    if (not isinstance(options, list)
                            or not all(isinstance(option, str) for option in options)
                            or options.count(value) != 1):
                        reason = "option_not_unique"
            if reason is None:
                checks[key] = value
                if current != value:
                    operation = {"text": "replace", "select": "select_exact", "date": "replace"}[kind]
                    action = {"key": key, "ref": ref, "operation": operation, "value": value}
                    if calendar:
                        action.update(operation="pick_date", year=target.year,
                                      month=target.month, day=target.day)
                    actions.append(action)
        if reason:
            problems.append({"key": key, "reason": reason})

    return {
        "status": "blocked" if problems else "ready",
        "actions": [] if problems else actions,
        "checks": {} if problems else checks,
        "skipped_optional": skipped,
        "problems": problems,
    }


def verify(result, observed):
    """Check a fresh readback. Values are deliberately omitted from failures."""
    checks = result.get("checks")
    if result.get("status") != "ready" or not checks or not isinstance(observed, dict):
        return {"status": "blocked", "differences": []}
    differences = [key for key, value in checks.items() if observed.get(key) != value]
    return {"status": "mismatch" if differences else "verified", "differences": differences}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["plan", "verify"])
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    result = plan(data) if args.mode == "plan" else verify(data["plan"], data["observed"])
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
