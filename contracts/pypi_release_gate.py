# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

"""Hash-pinned release decisions from independently observed PyPI manifests."""

import datetime
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from genlayer import TreeMap, allow_storage, gl, u64


PYPI = "https://pypi.org/pypi/"
MAX_BYTES = 512 * 1024
MAX_FILES = 256
HISTORY_SIZE = 16
MAX_U64 = (1 << 64) - 1
NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?"
VERSION = (
    r"(?:(?:[1-9][0-9]*)!)?[0-9]+(?:\.[0-9]+)*"
    r"(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?"
    r"(?:\+[a-z0-9]+(?:\.[a-z0-9]+)*)?"
)
FILENAME = r"[A-Za-z0-9][A-Za-z0-9._+!-]{0,199}"
SHA256 = r"[0-9a-fA-F]{64}"


@allow_storage
@dataclass
class Release:
    sequence: u64
    checked_at: u64
    manifest: str
    summary: str


def _name(value: str) -> str:
    if not re.fullmatch(NAME, value):
        raise gl.vm.UserError("Expected a valid ASCII package name")
    return re.sub(r"[-_.]+", "-", value).lower()


def _identity(project: str, version: str) -> tuple[str, str, str]:
    project, version = _name(project.strip()), version.strip().lower()
    if len(version) > 80 or not re.fullmatch(VERSION, version):
        raise gl.vm.UserError("Expected an exact PyPI version in normalized form")
    return project, version, f"{project}:{version}"


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _normalize(data: Any, project: str, version: str) -> str:
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        raise gl.vm.UserError("PyPI: missing release identity")
    name = info.get("name")
    returned_version = info.get("version")
    if (not isinstance(name, str) or _name(name) != project
            or not isinstance(returned_version, str) or returned_version.lower() != version):
        raise gl.vm.UserError("PyPI: release identity mismatch")
    files = data.get("urls")
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise gl.vm.UserError("PyPI: invalid or unsupported file list")
    manifest = {}
    for entry in files:
        if not isinstance(entry, dict):
            raise gl.vm.UserError("PyPI: malformed artifact")
        name = entry.get("filename")
        digests = entry.get("digests")
        sha256 = digests.get("sha256") if isinstance(digests, dict) else None
        yanked = entry.get("yanked")
        if (not isinstance(name, str) or not re.fullmatch(FILENAME, name) or name in manifest
                or not isinstance(sha256, str) or not re.fullmatch(SHA256, sha256)
                or type(yanked) is not bool):
            raise gl.vm.UserError("PyPI: invalid or duplicate artifact")
        manifest[name] = [sha256.lower(), yanked]
    return _json({"exists": True, "files": manifest})


def _collect(project: str, version: str) -> str:
    url = PYPI + project + "/" + quote(version, safe="") + "/json"
    response = gl.nondet.web.get(url, headers={"Accept": "application/json"})
    if response.status not in (200, 404) or response.body is None or len(response.body) > MAX_BYTES:
        raise gl.vm.UserError("PyPI: registry response unavailable")
    try:
        data = json.loads(response.body)
    except (ValueError, RecursionError):
        raise gl.vm.UserError("PyPI: invalid registry JSON") from None
    if response.status == 404:
        if not isinstance(data, dict) or data.get("message") != "Not Found":
            raise gl.vm.UserError("PyPI: unrecognized not-found response")
        return _json({"exists": False, "files": {}})
    return _normalize(data, project, version)


def _classify(manifest: dict) -> tuple[str, int]:
    files = manifest["files"]
    count = len(files)
    yanked = sum(1 for _, value in files.values() if value)
    if not manifest["exists"]:
        return "missing_release", yanked
    if not count:
        return "no_files", yanked
    if yanked == count:
        return "all_yanked", yanked
    return ("partially_yanked" if yanked else "available"), yanked


def _changes(previous: dict, current: dict) -> dict[str, int]:
    old_names, new_names = set(previous), set(current)
    common = old_names & new_names
    return {
        "added": len(new_names - old_names),
        "removed": len(old_names - new_names),
        "digest_changed": sum(previous[n][0] != current[n][0] for n in common),
        "newly_yanked": sum(not previous[n][1] and current[n][1] for n in common),
        "unyanked": sum(previous[n][1] and not current[n][1] for n in common),
    }


class PyPIReleaseGate(gl.Contract):
    releases: TreeMap[str, Release]
    history: TreeMap[str, str]

    def __init__(self):
        pass

    @gl.public.write
    def observe(self, project: str, version: str, expected_sequence: u64) -> u64:
        project, version, key = _identity(project, version)
        previous = self.releases.get(key)
        sequence = int(previous.sequence) if previous is not None else 0
        if sequence != expected_sequence or sequence == MAX_U64:
            raise gl.vm.UserError("Observation sequence mismatch or exhausted")
        checked_at = u64(int(datetime.datetime.now(datetime.timezone.utc).timestamp()))
        if previous is not None and checked_at < previous.checked_at:
            raise gl.vm.UserError("Observation predates the current checkpoint")

        def leader() -> str:
            return _collect(project, version)

        def validator(proposal: gl.vm.Result) -> bool:
            try:
                observed = leader()
            except gl.vm.UserError as error:
                return isinstance(proposal, gl.vm.UserError) and error.message == proposal.message
            return isinstance(proposal, gl.vm.Return) and proposal.calldata == observed

        manifest_json = gl.vm.run_nondet_unsafe(leader, validator)
        manifest = json.loads(manifest_json)
        old_files = json.loads(previous.manifest)["files"] if previous is not None else {}
        state, yanked = _classify(manifest)
        sequence += 1
        summary = _json({
            "sequence": str(sequence),
            "checked_at": str(checked_at),
            "state": state,
            "file_count": len(manifest["files"]),
            "yanked_count": yanked,
            "manifest_sha256": hashlib.sha256(manifest_json.encode("ascii")).hexdigest(),
            "changes": _changes(old_files, manifest["files"]),
        })
        self.releases[key] = Release(u64(sequence), checked_at, manifest_json, summary)
        self.history[f"{key}:{sequence % HISTORY_SIZE}"] = summary
        return u64(sequence)

    @gl.public.view
    def get_checkpoint(self, project: str, version: str) -> str:
        project, version, key = _identity(project, version)
        record = self.releases.get(key)
        result = {"project": project, "version": version, "sequence": "0", "state": "unobserved"}
        if record is not None:
            result.update(json.loads(record.summary))
        return _json(result)

    @gl.public.view
    def get_manifest(self, project: str, version: str) -> str:
        _, _, key = _identity(project, version)
        record = self.releases.get(key)
        return record.manifest if record is not None else ""

    @gl.public.view
    def get_history(self, project: str, version: str, sequence: u64) -> str:
        _, _, key = _identity(project, version)
        entry = self.history.get(f"{key}:{int(sequence) % HISTORY_SIZE}")
        if entry is None or json.loads(entry)["sequence"] != str(sequence):
            return ""
        return entry

    @gl.public.view
    def artifact_gate(
        self, project: str, version: str, filename: str, sha256: str,
        expected_sequence: u64, min_checked_at: u64, allow_yanked: bool,
    ) -> str:
        _, _, key = _identity(project, version)
        if not re.fullmatch(FILENAME, filename) or not re.fullmatch(SHA256, sha256):
            raise gl.vm.UserError("Expected an exact artifact filename and SHA-256")
        record = self.releases.get(key)
        if record is None:
            return "unobserved"
        if record.sequence != expected_sequence:
            return "checkpoint_changed"
        if record.checked_at < min_checked_at:
            return "stale"
        manifest = json.loads(record.manifest)
        if not manifest["exists"]:
            return "missing_release"
        artifact = manifest["files"].get(filename)
        if artifact is None:
            return "missing_artifact"
        if artifact[0] != sha256.lower():
            return "digest_mismatch"
        if artifact[1]:
            return "allowed_yanked_override" if allow_yanked else "blocked_yanked"
        return "allowed"
