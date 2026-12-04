import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).parent))
from package_check import check, check_expert, check_project, entry_names, main


MANIFEST = {
    "name": "synthetic-entry",
    "version": "0.2.0",
    "agentName": "synthetic-agent",
    "agents": ["./agents/agent.md"],
    "avatar": "avatar.png",
}
COMPONENTS = {
    "agents/agent.md": "# agent\n",
    "skills/demo/SKILL.md": "version: 0.2.0\n",
    "skills/demo/notes.md": "synthetic notes\n",
}
CHINESE = {"skills/demo/字段.md": "synthetic field\n"}


def write_zip(path, entries):
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return path


def drop_utf8_flags(path):
    """Clear the UTF-8 name flag the way Info-ZIP builds such archives."""
    data = bytearray(path.read_bytes())
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        index = 0
        while True:
            index = data.find(signature, index)
            if index < 0:
                break
            flags = int.from_bytes(data[index + offset:index + offset + 2], "little") & ~0x800
            data[index + offset:index + offset + 2] = flags.to_bytes(2, "little")
            index += 4
    path.write_bytes(bytes(data))
    return path


class PackageCheckTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def expert(self, manifest=None, extra=None, name="synthetic-entry-expert-0.2.0.zip"):
        entries = {
            ".codebuddy-plugin/plugin.json": json.dumps(manifest or MANIFEST),
            "README.md": "see [skill](skills/demo/SKILL.md)\n",
            "avatar.png": b"synthetic avatar",
            **COMPONENTS,
        }
        entries.update(extra or {})
        return write_zip(self.root / name, entries)

    def project(self, entries=None, name="synthetic-entry-project-0.2.0.zip"):
        mirrored = {f".codebuddy/{path}": content for path, content in COMPONENTS.items()}
        return write_zip(self.root / name, {
            "AGENTS.md": "# project\n",
            "README.md": "see [skill](.codebuddy/skills/demo/SKILL.md)\n",
            **mirrored,
            **(entries or {}),
        })

    def reasons(self, result):
        return [problem["reason"] for problem in result["problems"]]

    def test_matching_archives_pass(self):
        result = check(self.expert(), self.project(), "0.2.0")
        self.assertEqual(result, {"status": "ok", "problems": []})

    def test_expert_alone_reports_declared_and_readme_gaps(self):
        expert = write_zip(self.root / "synthetic-entry-expert-0.2.0.zip", {
            ".codebuddy-plugin/plugin.json": json.dumps(MANIFEST),
        })
        self.assertEqual(self.reasons(check_expert(expert)),
                         ["missing_declared_file", "missing_declared_file", "missing_readme"])

    def test_version_must_agree_with_option_and_filename(self):
        self.assertEqual(self.reasons(check_expert(self.expert(), "0.3.0")), ["version_mismatch"])
        renamed = self.expert(name="synthetic-entry-expert-0.2.1.zip")
        self.assertEqual(self.reasons(check_expert(renamed)), ["filename_version_mismatch"])

    def test_invalid_manifest_is_reported_not_raised(self):
        expert = write_zip(self.root / "synthetic-entry-expert-0.2.0.zip", {
            ".codebuddy-plugin/plugin.json": "{not json",
        })
        self.assertEqual(self.reasons(check_expert(expert)), ["invalid_manifest"])
        missing_version = write_zip(self.root / "synthetic-entry-expert-0.2.0.zip", {
            ".codebuddy-plugin/plugin.json": json.dumps({**MANIFEST, "version": ""}),
        })
        self.assertEqual(self.reasons(check_expert(missing_version)), ["invalid_manifest_field"])

    def test_unreadable_archive_is_reported(self):
        broken = self.root / "broken.zip"
        broken.write_bytes(b"not a zip")
        self.assertEqual(self.reasons(check_expert(broken)), ["unreadable_archive"])
        self.assertEqual(self.reasons(check_project(broken)), ["unreadable_archive"])

    def test_project_reports_missing_and_diverged_mirrors(self):
        diverged = self.project({
            ".codebuddy/agents/agent.md": "# agent\n",
            ".codebuddy/skills/demo/SKILL.md": "version: 0.1.0\n",
            ".codebuddy/skills/demo/notes.md": "synthetic notes\n",
        })
        self.assertEqual(self.reasons(check_project(diverged, self.expert())),
                         ["diverged_mirror_file"])
        orphan = self.project({**{f".codebuddy/{path}": content for path, content in COMPONENTS.items()},
                               ".codebuddy/skills/gone.md": "stale\n"})
        self.assertEqual(self.reasons(check_project(orphan, self.expert())), ["orphan_mirror_file"])

    def test_project_without_expert_only_checks_itself(self):
        self.assertEqual(check_project(self.project()), {"status": "ok", "problems": []})
        unrewritten = write_zip(self.root / "synthetic-entry-project-0.2.0.zip", {
            "AGENTS.md": "# project\n",
            "README.md": "see [skill](skills/demo/SKILL.md)\n",
        })
        self.assertEqual(self.reasons(check_project(unrewritten)), ["unrewritten_readme_link"])
        unlinked = write_zip(self.root / "synthetic-entry-project-0.2.0.zip", {
            "AGENTS.md": "# project\n",
            "README.md": "no links here\n",
        })
        self.assertEqual(self.reasons(check_project(unlinked)), ["unrewritten_readme_link"])

    def test_missing_component_in_project_is_reported(self):
        project = write_zip(self.root / "synthetic-entry-project-0.2.0.zip", {
            "AGENTS.md": "# project\n",
            "README.md": "see [skill](.codebuddy/skills/demo/SKILL.md)\n",
            ".codebuddy/agents/agent.md": "# agent\n",
        })
        self.assertEqual(self.reasons(check_project(project, self.expert())),
                         ["missing_mirror_file", "missing_mirror_file"])

    def test_project_only_files_are_not_mirror_problems(self):
        project = self.project({
            ".codebuddy/commands/check.md": "---\ndescription: synthetic\n---\n",
            "flow-reference.html": "<html></html>",
        })
        self.assertEqual(check_project(project, self.expert()), {"status": "ok", "problems": []})

    def test_broken_expert_does_not_hide_project_problems(self):
        broken = self.root / "broken-expert.zip"
        broken.write_bytes(b"not a zip")
        project = write_zip(self.root / "synthetic-entry-project-0.2.0.zip", {
            "README.md": "no links here\n",
        })
        self.assertEqual(self.reasons(check(broken, project)),
                         ["unreadable_archive", "missing_project_file", "unrewritten_readme_link"])

    def test_unreadable_expert_does_not_invent_mirror_gaps(self):
        expert = write_zip(self.root / "synthetic-entry-expert-0.2.0.zip", {
            "README.md": "see [skill](skills/demo/SKILL.md)\n",
            "avatar.png": b"synthetic avatar",
            **COMPONENTS,
        })
        reasons = self.reasons(check(expert, self.project()))
        self.assertIn("missing_manifest", reasons)
        self.assertNotIn("missing_mirror_file", reasons)
        self.assertEqual(reasons[-1], "missing_manifest")

    def test_unsupported_compression_is_reported(self):
        expert = self.expert()
        data = bytearray(expert.read_bytes())
        for signature, offset in ((b"PK\x03\x04", 8), (b"PK\x01\x02", 10)):
            index = 0
            while True:
                index = data.find(signature, index)
                if index < 0:
                    break
                data[index + offset:index + offset + 2] = (99).to_bytes(2, "little")
                index += 4
        expert.write_bytes(bytes(data))
        self.assertEqual(self.reasons(check_expert(expert)), ["unreadable_archive"])

    def test_directory_entries_are_not_mirror_problems(self):
        project = self.project({".codebuddy/skills/": b"", ".codebuddy/skills/demo/": b""})
        self.assertEqual(check_project(project, self.expert()), {"status": "ok", "problems": []})

    def test_non_ascii_names_survive_a_declared_encoding(self):
        expert = self.expert(extra=CHINESE)
        project = self.project({f".codebuddy/{path}": content for path, content in CHINESE.items()})
        self.assertEqual(check(expert, project), {"status": "ok", "problems": []})

    def test_names_without_utf8_flag_are_reported_once(self):
        expert = drop_utf8_flags(self.expert(extra=CHINESE))
        project = drop_utf8_flags(
            self.project({f".codebuddy/{path}": content for path, content in CHINESE.items()})
        )
        reasons = self.reasons(check(expert, project))
        self.assertEqual(reasons, ["undeclared_entry_encoding", "undeclared_entry_encoding"])
        payload = check(expert, project)["problems"][0]
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["example"], "skills/demo/字段.md")

    def test_recovered_names_drive_the_comparison(self):
        expert = self.expert(extra=CHINESE)
        project = drop_utf8_flags(
            self.project({f".codebuddy/{path}": content for path, content in CHINESE.items()})
        )
        reasons = self.reasons(check(expert, project))
        self.assertEqual(reasons, ["undeclared_entry_encoding"])
        self.assertNotIn("missing_mirror_file", reasons)
        self.assertNotIn("orphan_mirror_file", reasons)

    def test_duplicate_intended_names_are_not_dropped_silently(self):
        class Entry:
            def __init__(self, name):
                self.filename = name

        class Archive:
            def infolist(self):
                return [Entry("a/字段.md"), Entry("a/σ¡ùµ«╡.md")]

        names, problems = entry_names(Archive())
        self.assertEqual([problem["reason"] for problem in problems],
                         ["undeclared_entry_encoding", "duplicate_entry_name"])
        self.assertEqual(names, {"a/字段.md": "a/字段.md"})

    def test_declared_inventory_catches_missing_and_stray_files(self):
        declared = [*COMPONENTS, "skills/demo/absent.md"]
        stray = self.expert(extra={".DS_Store": b"junk"})
        self.assertEqual(self.reasons(check_expert(stray, components=declared)),
                         ["missing_component", "stray_file"])
        clean = self.expert()
        self.assertEqual(self.reasons(check_expert(clean, components=list(COMPONENTS))), [])

    def test_declared_inventory_reaches_a_lone_project_archive(self):
        project = self.project()
        self.assertEqual(
            self.reasons(check_project(project, components=[*COMPONENTS, "skills/demo/absent.md"])),
            ["missing_mirror_file"],
        )

    def test_declared_inventory_is_read_from_a_file(self):
        components = self.root / "components.json"
        components.write_text(json.dumps([*COMPONENTS, "skills/demo/absent.md", "./skills/demo/absent.md"]),
                              encoding="utf-8")
        expert, project = self.expert(), self.project()
        result = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "package_check.py"),
             str(expert), str(project), "--components", str(components)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1)
        # The expert inventory already reports the gap; the project is not asked twice.
        self.assertEqual(self.reasons(json.loads(result.stdout)), ["missing_component"])
        broken = self.root / "broken-components.json"
        broken.write_text("{\"not\": \"a list\"}", encoding="utf-8")
        rejected = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "package_check.py"),
             str(expert), "--components", str(broken)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(rejected.returncode, 2)

    def test_declared_inventory_is_normalized_for_api_callers(self):
        expert = self.expert()
        loose = ["./agents/agent.md", *COMPONENTS, "skills/demo/notes.md"]
        self.assertEqual(check_expert(expert, components=loose), {"status": "ok", "problems": []})
        self.assertEqual(check_expert(expert, components=[]), {"status": "ok", "problems": []})

    def test_directory_entries_are_not_stray_files(self):
        expert = self.expert(extra={"skills/": b"", "skills/demo/": b""})
        self.assertEqual(check_expert(expert, components=list(COMPONENTS)),
                         {"status": "ok", "problems": []})

    def test_declared_inventory_also_scans_a_lone_project_mirror(self):
        project = self.project({".codebuddy/skills/demo/extra.md": "stale\n"})
        self.assertEqual(self.reasons(check_project(project, components=list(COMPONENTS))),
                         ["orphan_mirror_file"])

    def test_component_file_must_be_a_non_empty_list(self):
        expert = self.expert()
        cases = {"absent.json": None, "empty.json": "[]", "mixed.json": "[1]",
                 "object.json": "{}"}
        for name, content in cases.items():
            path = self.root / name
            if content is not None:
                path.write_text(content, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(Path(__file__).parent / "package_check.py"),
                 str(expert), "--components", str(path)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2, name)

    def test_cli_accepts_a_declared_inventory(self):
        components = self.root / "components.json"
        components.write_text(json.dumps(list(COMPONENTS)), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "package_check.py"),
             str(self.expert()), str(self.project()), "--components", str(components)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_cli_exit_codes_follow_status(self):
        expert, project = self.expert(), self.project()
        ok = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "package_check.py"),
             str(expert), str(project), "--expect-version", "0.2.0"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(json.loads(ok.stdout)["status"], "ok")
        bad = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "package_check.py"),
             str(expert), "--expect-version", "0.3.0"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(json.loads(bad.stdout)["status"], "problems")

    def test_main_reports_problems_in_stdout(self):
        empty = write_zip(self.root / "synthetic-entry-expert-0.2.0.zip", {})
        output = self.root / "stdout.txt"
        with open(output, "w", encoding="utf-8") as handle:
            original, sys.stdout = sys.stdout, handle
            try:
                code = main([str(empty)])
            finally:
                sys.stdout = original
        self.assertEqual(code, 1)
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(payload["problems"][0]["reason"], "missing_manifest")


if __name__ == "__main__":
    unittest.main()
