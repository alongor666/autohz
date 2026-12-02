"""Assess required evidence and plan or verify one observed form section."""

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


def sourced(item):
    return (
        isinstance(item, dict)
        and isinstance(item.get("value"), str)
        and bool(item["value"].strip())
        and isinstance(item.get("source"), str)
        and bool(item["source"].strip())
    )


def readiness(contract, evidence):
    """Check the whole case against a separately approved field contract."""
    if not isinstance(contract, dict) or not isinstance(evidence, dict):
        return {"status": "blocked", "problems": [{"reason": "invalid_readiness_input"}]}
    groups = {phase: contract.get(phase) for phase in ("before_save", "after_save")}
    version = contract.get("version")
    if not (
        isinstance(version, str) and version.strip()
        and all(isinstance(keys, list) and keys for keys in groups.values())
        and all(isinstance(key, str) and key.strip() for keys in groups.values() for key in keys)
    ):
        return {"status": "blocked", "problems": [{"reason": "invalid_required_field_contract"}]}
    keys = groups["before_save"] + groups["after_save"]
    if len(set(keys)) != len(keys):
        return {"status": "blocked", "problems": [{"reason": "duplicate_required_field"}]}
    if evidence.get("contract_version") != version or not isinstance(evidence.get("fields"), dict):
        return {"status": "blocked", "problems": [{"reason": "evidence_contract_mismatch"}]}

    problems = []
    pending = {phase: [] for phase in groups}
    for phase, required in groups.items():
        for key in required:
            item = evidence["fields"].get(key)
            state = item.get("status") if isinstance(item, dict) else None
            if state in ("missing", "conflict"):
                problems.append({"key": key, "reason": state})
            elif not sourced(item):
                problems.append({"key": key, "reason": "missing_sourced_value"})
            elif state == "pending_system":
                check = item.get("system_check")
                if isinstance(check, str) and check.strip():
                    pending[phase].append(key)
                else:
                    problems.append({"key": key, "reason": "missing_system_check"})
            elif state != "verified":
                problems.append({"key": key, "reason": "required_field_not_verified"})
    status = "evidence_complete"
    if problems:
        status = "blocked"
    elif pending["before_save"]:
        status = "pending_before_save"
    return {"status": status, "problems": problems, "pending_system": pending}


def check_control(control, item, references):
    ref = control.get("ref")
    if not isinstance(ref, str) or references[ref] != 1:
        return "control_not_unique"
    if control.get("visible") is not True:
        return "required_control_not_visible"
    if not sourced(item):
        return "missing_sourced_value"
    kind = control.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return "unsupported_control"
    value = item["value"]
    if kind == "date":
        try:
            as_date(value)
        except ValueError:
            return "invalid_date"
    if control.get("current") == value:
        return None
    if not (control.get("editable") is True
            or (kind == "date" and control.get("calendar") is True)):
        return "different_read_only_value"
    if kind == "select":
        options = control.get("options")
        if (not isinstance(options, list)
                or not all(isinstance(option, str) for option in options)
                or options.count(value) != 1):
            return "option_not_unique"
    return None


def plan(snapshot):
    """Return fill operations only when the entire observed section can proceed."""
    if not isinstance(snapshot, dict):
        snapshot = {}
    controls = snapshot.get("controls")
    evidence = snapshot.get("evidence")
    required_keys = snapshot.get("expected_required", [])
    one_of = snapshot.get("required_one_of", [])
    if not (
        isinstance(controls, list)
        and isinstance(evidence, dict)
        and isinstance(required_keys, list)
        and all(isinstance(key, str) and key.strip() for key in required_keys)
        and isinstance(one_of, list)
        and all(isinstance(group, list) and len(group) >= 2
                and all(isinstance(key, str) and key.strip() for key in group)
                and len(set(group)) == len(group)
                for group in one_of)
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
    required_set = {control["key"] for control in required}
    problems = [
        {"key": key, "reason": "required_control_not_observed"}
        for key in dict.fromkeys(required_keys)
        if key not in required_set
    ]
    unique = {control["key"]: control for control in controls
              if counts[control["key"]] == 1}
    for group in one_of:
        candidates = [key for key in group if key in unique
                      and check_control(unique[key], evidence.get(key), references) is None]
        if not candidates:
            problems.append({"keys": group, "reason": "conditional_required_missing"})
            continue
        # Prefer verified existing values. Otherwise retain any already-required
        # member, then use source priority in the explicitly observed rule.
        chosen = min(candidates, key=lambda key: (
            unique[key].get("current") != evidence[key]["value"], key not in required_set,
        ))
        required_set.add(chosen)
    required = [control for control in controls if control["key"] in required_set
                and (control["required"] is True or counts[control["key"]] == 1)]
    actions = []
    checks = {}
    skipped = sorted({control["key"] for control in controls
                      if control["required"] is False and control["key"] not in required_set})
    if not required and not problems:
        problems.append({"reason": "no_required_controls_observed"})

    for control in required:
        key = control["key"]
        result = evidence.get(key)
        reason = ("control_not_unique" if counts[key] != 1
                  else check_control(control, result, references))
        if reason:
            problems.append({"key": key, "reason": reason})
            continue
        value = result["value"]
        checks[key] = value
        if control.get("current") == value:
            continue
        kind = control["kind"]
        operation = "select_exact" if kind == "select" else "replace"
        action = {"key": key, "ref": control["ref"], "operation": operation, "value": value}
        if kind == "date" and control.get("editable") is not True:
            target = as_date(value)
            action.update(operation="pick_date", year=target.year, month=target.month, day=target.day)
        actions.append(action)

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
    parser.add_argument("mode", choices=["plan", "verify", "readiness"])
    parser.add_argument("input", type=Path)
    parser.add_argument("--contract", type=Path, help="Required-field contract for readiness mode")
    args = parser.parse_args()
    if (args.mode == "readiness") != (args.contract is not None):
        parser.error("Provide --contract only in readiness mode")
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    if args.mode == "readiness":
        contract = json.loads(args.contract.read_text(encoding="utf-8-sig"))
        result = readiness(contract, data)
    elif args.mode == "plan":
        result = plan(data)
    else:
        result = verify(data["plan"], data["observed"])
    print(json.dumps(result, ensure_ascii=False))
    if args.mode == "readiness" and result["status"] != "evidence_complete":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
