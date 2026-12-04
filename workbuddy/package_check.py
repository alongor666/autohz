"""Compare a built expert archive with its project mirror before publishing.

The expert archive carries the manifest and the files the client installs. The
project archive carries the same files under .codebuddy/ for a plain workspace.
Both are built from one source tree, so any difference between them is a
packaging mistake: a component left out, a stale copy, an unrewritten link.
This module reports those differences instead of leaving them to a manual look.

The mirrored trees must match exactly. Files only the project archive needs,
such as its own AGENTS.md or a command stub outside the mirrored trees, are
the project's business and are not reported.

No component list is needed: the inventory comes from the archives, so this
repository never holds one. A caller may pass one anyway, to catch a component
that was never added to the archive at all.
"""

import argparse
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile


MANIFEST = ".codebuddy-plugin/plugin.json"
METADATA = {MANIFEST, "README.md"}
UNREADABLE = (BadZipFile, OSError, RuntimeError, NotImplementedError)
BLOCKING = {"unreadable_archive", "missing_manifest", "invalid_manifest", "invalid_manifest_field"}


def report(problems):
    return {"status": "problems" if problems else "ok", "problems": problems}


def declared_name(name):
    """Recover a name written as UTF-8 without the UTF-8 flag of the archive.

    A name that is already ASCII is returned as None. A genuine cp437 name only
    collides when its bytes happen to form valid UTF-8, which double encoding
    makes indistinguishable from a missing flag; such a name is rare and wrong
    by one name, not by a file.
    """
    if name.isascii():
        return None
    try:
        recovered = name.encode("cp437").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None
    return recovered if recovered != name else None


def entry_names(archive):
    """Map each intended name to the stored name reads must use.

    Some tools, Info-ZIP among them, store UTF-8 names without setting the
    UTF-8 flag. Readers then decode those bytes as cp437 and see mojibake, so
    every such name looks missing. The stored name is kept for reads and an
    encoding problem is reported once instead of per file.
    """
    names = {}
    undeclared = []
    problems = []
    for info in archive.infolist():
        intended = declared_name(info.filename)
        if intended is not None:
            undeclared.append(info.filename)
        key = intended or info.filename
        if key in names and names[key] != info.filename:
            problems.append({"reason": "duplicate_entry_name", "path": key})
            continue
        names[key] = info.filename
    if undeclared:
        problems.insert(0, {"reason": "undeclared_entry_encoding", "count": len(undeclared),
                            "example": declared_name(undeclared[0]), "stored": undeclared[0]})
    return names, problems


def read_manifest(archive, names):
    """Return the parsed manifest or the problem that prevents reading it."""
    if MANIFEST not in names:
        return None, [{"reason": "missing_manifest", "path": MANIFEST}]
    try:
        manifest = json.loads(archive.read(names[MANIFEST]).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        return None, [{"reason": "invalid_manifest", "detail": str(error)}]
    if not isinstance(manifest, dict):
        return None, [{"reason": "invalid_manifest", "detail": "not an object"}]
    problems = []
    for key in ("name", "version", "agentName", "avatar"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            problems.append({"reason": "invalid_manifest_field", "field": key})
    agents = manifest.get("agents")
    if not isinstance(agents, list) or not agents or not all(
        isinstance(agent, str) and agent.strip() for agent in agents
    ):
        problems.append({"reason": "invalid_manifest_field", "field": "agents"})
    return (None if problems else manifest), problems


def component_names(names, ignore=()):
    """Archive entries that must also exist in the project mirror."""
    ignored = {MANIFEST, "README.md", *ignore}
    return sorted(name for name in names if name not in ignored and not name.endswith("/"))


def declared_files(manifest):
    """Manifest entries the client resolves relative to the archive root."""
    return [normalize(manifest["avatar"]), *(normalize(agent) for agent in manifest["agents"])]


def normalize(entry):
    """Archive paths are written with forward slashes and no leading ./."""
    path = Path(entry).as_posix()
    return path[2:] if path.startswith("./") else path


def avatar_entry(manifest):
    return normalize(manifest["avatar"])


def normalize_components(components):
    """Deduplicate and normalize a declared inventory. An empty one declares nothing."""
    if not components:
        return None
    return list(dict.fromkeys(normalize(entry) for entry in components))


def load_components(path):
    """Read a declared inventory, so a component that was never added is caught."""
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries or not all(
        isinstance(entry, str) and entry.strip() for entry in entries
    ):
        raise ValueError("Expected a JSON array of non-empty component paths")
    return normalize_components(entries)


def check_expert(path, expect_version=None, components=None):
    """Check one expert archive on its own."""
    path = Path(path)
    components = normalize_components(components)
    try:
        with ZipFile(path) as archive:
            names, problems = entry_names(archive)
            manifest, manifest_problems = read_manifest(archive, names)
            problems.extend(manifest_problems)
            if manifest is None:
                return report(problems)
            for entry in declared_files(manifest):
                if entry not in names:
                    problems.append({"reason": "missing_declared_file", "path": entry})
            if "README.md" not in names:
                problems.append({"reason": "missing_readme"})
            version = manifest["version"]
            if expect_version and version != expect_version:
                problems.append({"reason": "version_mismatch",
                                 "expected": expect_version, "actual": version})
            if not path.stem.endswith(f"-{version}"):
                problems.append({"reason": "filename_version_mismatch",
                                 "filename": path.name, "version": version})
            if components:
                for component in components:
                    if component not in names:
                        problems.append({"reason": "missing_component", "path": component})
                allowed = set(METADATA) | {avatar_entry(manifest), *components}
                for name in sorted(names):
                    if name not in allowed and not name.endswith("/"):
                        problems.append({"reason": "stray_file", "path": name})
            return report(problems)
    except UNREADABLE as error:
        return report([{"reason": "unreadable_archive", "detail": str(error)}])


def check_project(path, expert_path=None, components=None):
    """Check one project archive, optionally against the expert archive."""
    path = Path(path)
    try:
        with ZipFile(path) as archive:
            names, problems = entry_names(archive)
            for required in ("AGENTS.md", "README.md"):
                if required not in names:
                    problems.append({"reason": "missing_project_file", "path": required})
            if "README.md" in names:
                readme = archive.read(names["README.md"]).decode("utf-8", "replace")
                if "](skills/" in readme:
                    problems.append({"reason": "unrewritten_readme_link",
                                     "detail": "](skills/ remains"})
                elif "](.codebuddy/" not in readme:
                    problems.append({"reason": "unrewritten_readme_link",
                                     "detail": "no .codebuddy/ link"})
            if expert_path is None:
                declared = normalize_components(components)
                if declared:
                    mirrors = {f".codebuddy/{component}" for component in declared}
                    roots = {component.split("/", 1)[0] for component in declared}
                    for component in declared:
                        mirror = f".codebuddy/{component}"
                        if mirror not in names:
                            problems.append({"reason": "missing_mirror_file", "path": mirror})
                    for name in sorted(names):
                        if not name.startswith(".codebuddy/") or name.endswith("/"):
                            continue
                        relative = name[len(".codebuddy/"):]
                        if name not in mirrors and relative.split("/", 1)[0] in roots:
                            problems.append({"reason": "orphan_mirror_file", "path": name})
                return report(problems)
            try:
                expert = ZipFile(expert_path)
            except UNREADABLE as error:
                problems.append({"reason": "unreadable_archive", "path": str(expert_path),
                                 "detail": str(error)})
                return report(problems)
            with expert:
                expert_names, _ = entry_names(expert)
                expert_manifest, _ = read_manifest(expert, expert_names)
                if expert_manifest is None:
                    return report(problems)
                avatar = [avatar_entry(expert_manifest)]
                components = component_names(expert_names, ignore=avatar)
                for component in components:
                    mirror = f".codebuddy/{component}"
                    if mirror not in names:
                        problems.append({"reason": "missing_mirror_file", "path": mirror})
                    elif expert.read(expert_names[component]) != archive.read(names[mirror]):
                        problems.append({"reason": "diverged_mirror_file", "path": mirror})
                expected = set(components) | set(METADATA) | set(avatar)
                roots = {component.split("/", 1)[0] for component in components}
                for name in sorted(names):
                    if not name.startswith(".codebuddy/") or name.endswith("/"):
                        continue
                    relative = name[len(".codebuddy/"):]
                    if relative not in expected and relative.split("/", 1)[0] in roots:
                        problems.append({"reason": "orphan_mirror_file", "path": name})
            return report(problems)
    except UNREADABLE as error:
        return report([{"reason": "unreadable_archive", "detail": str(error)}])


def check(expert_path, project_path=None, expect_version=None, components=None):
    """Check whichever archives the caller has, comparing only a readable pair."""
    result = check_expert(expert_path, expect_version, components)
    if project_path is None:
        return result
    unreadable = any(problem["reason"] in BLOCKING for problem in result["problems"])
    problems = list(result["problems"])
    problems.extend(check_project(project_path, None if unreadable else expert_path,
                                  components)["problems"])
    return report(problems)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expert", type=Path)
    parser.add_argument("project", type=Path, nargs="?")
    parser.add_argument("--expect-version", help="version the manifest and filename must carry")
    parser.add_argument("--components", type=Path,
                        help="JSON array of component paths the archive must carry")
    arguments = parser.parse_args(argv)
    components = None
    if arguments.components:
        try:
            components = load_components(arguments.components)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    result = check(arguments.expert, arguments.project, arguments.expect_version, components)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
