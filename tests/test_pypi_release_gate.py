import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen

import pytest


CONTRACT = str(Path(__file__).resolve().parents[1] / "contracts/pypi_release_gate.py")
PROJECT = "example-tools"
VERSION = "1.2.3"
WHEEL = "example_tools-1.2.3-py3-none-any.whl"
SDIST = "example_tools-1.2.3.tar.gz"
TIME = 1796716800  # 2026-12-08 08:00 UTC
DIGEST = "a" * 64
OTHER = "b" * 64


@pytest.fixture
def gate(direct_deploy, direct_vm):
    direct_vm.warp("2026-12-08T08:00:00+00:00")
    return direct_deploy(CONTRACT, sdk_version="v0.2.16")


def art(name=WHEEL, digest=DIGEST, yanked=False, reason=""):
    return {"filename": name, "digests": {"sha256": digest}, "yanked": yanked, "yanked_reason": reason}


def source(vm, files=(), status=200, package=PROJECT, version=VERSION, body=None):
    vm.clear_mocks()
    url = f"https://pypi.org/pypi/{package}/{version}/json"
    payload = body if body is not None else json.dumps({
        "info": {"name": package, "version": version}, "urls": list(files),
    })
    vm.mock_web("^" + re.escape(url) + "$", {"method": "GET", "status": status, "body": payload})


def checkpoint(gate):
    return json.loads(gate.get_checkpoint(PROJECT, VERSION))


def decide(gate, sequence, digest=DIGEST, name=WHEEL, min_time=0, override=False):
    return gate.artifact_gate(PROJECT, VERSION, name, digest, sequence, min_time, override)


def test_exact_file_policy_on_partially_yanked_release(gate, direct_vm):
    assert decide(gate, 0) == "unobserved"
    source(direct_vm, [art(), art(SDIST, OTHER, True)])
    assert gate.observe("Example.Tools", VERSION, 0) == 1
    assert checkpoint(gate)["state"] == "partially_yanked"
    assert checkpoint(gate)["checked_at"] == str(TIME)
    assert decide(gate, 1, DIGEST.upper(), min_time=TIME) == "allowed"
    assert decide(gate, 1, OTHER) == "digest_mismatch"
    assert decide(gate, 1, OTHER, SDIST) == "blocked_yanked"
    assert decide(gate, 1, OTHER, SDIST, override=True) == "allowed_yanked_override"
    assert decide(gate, 1, DIGEST, SDIST, override=True) == "digest_mismatch"
    assert decide(gate, 1, min_time=TIME + 1) == "stale"
    assert decide(gate, 0) == "checkpoint_changed"


def test_changes_distinguish_yank_restore_remove_and_digest(gate, direct_vm):
    source(direct_vm, [art(yanked=True), art(SDIST)])
    gate.observe(PROJECT, VERSION, 0)
    source(direct_vm, [art(digest=OTHER), art(SDIST, yanked=True)])
    gate.observe(PROJECT, VERSION, 1)
    assert checkpoint(gate)["changes"] == {
        "added": 0, "removed": 0, "digest_changed": 1, "newly_yanked": 1, "unyanked": 1,
    }
    assert decide(gate, 2, OTHER) == "allowed"
    assert decide(gate, 2) == "digest_mismatch"
    first = json.loads(gate.get_history(PROJECT, VERSION, 1))
    assert first["manifest_sha256"] != checkpoint(gate)["manifest_sha256"]

    source(direct_vm, [art(SDIST, yanked=True)])
    gate.observe(PROJECT, VERSION, 2)
    assert checkpoint(gate)["state"] == "all_yanked"
    assert checkpoint(gate)["changes"]["removed"] == 1
    assert decide(gate, 3, OTHER) == "missing_artifact"

    source(direct_vm, status=404, body='{"message":"Not Found"}')
    gate.observe(PROJECT, VERSION, 3)
    assert decide(gate, 4) == "missing_release"
    source(direct_vm)
    gate.observe(PROJECT, VERSION, 4)
    assert checkpoint(gate)["state"] == "no_files"
    assert decide(gate, 5) == "missing_artifact"


def test_validator_ignores_order_and_reasons_but_rejects_hash_yank_and_removal(gate, direct_vm):
    source(direct_vm, [art(), art(SDIST, OTHER, True, "old note")])
    gate.observe(PROJECT, VERSION, 0)
    manifest = gate.get_manifest(PROJECT, VERSION)
    source(direct_vm, [art(SDIST, OTHER.upper(), True, "new note"), art()])
    assert direct_vm.run_validator() is True
    assert direct_vm.run_validator(leader_result=manifest.replace(DIGEST, OTHER, 1)) is False
    source(direct_vm, [art(SDIST, OTHER), art()])
    assert direct_vm.run_validator() is False
    source(direct_vm, [art()])
    assert direct_vm.run_validator() is False


def test_outage_and_invalid_payload_keep_previous_checkpoint(gate, direct_vm):
    source(direct_vm, [art()])
    gate.observe(PROJECT, VERSION, 0)
    direct_vm.warp("2026-12-08T08:00:10+00:00")
    source(direct_vm, status=429)
    with direct_vm.expect_revert("response unavailable"):
        gate.observe(PROJECT, VERSION, 1)
    source(direct_vm, status=404, body='{"message":"Gateway error"}')
    with direct_vm.expect_revert("unrecognized not-found response"):
        gate.observe(PROJECT, VERSION, 1)
    source(direct_vm, [art(), art()])
    with direct_vm.expect_revert("invalid or duplicate artifact"):
        gate.observe(PROJECT, VERSION, 1)
    source(direct_vm, body=json.dumps({"info": {"name": PROJECT, "version": "9.0"}, "urls": []}))
    with direct_vm.expect_revert("release identity mismatch"):
        gate.observe(PROJECT, VERSION, 1)
    assert checkpoint(gate)["checked_at"] == str(TIME)
    assert checkpoint(gate)["sequence"] == "1"
    direct_vm.clear_mocks()
    with direct_vm.expect_revert("sequence mismatch"):
        gate.observe(PROJECT, VERSION, 0)
    direct_vm.warp("2026-12-08T07:59:59+00:00")
    with direct_vm.expect_revert("predates"):
        gate.observe(PROJECT, VERSION, 1)


def test_ring_buffer_and_release_isolation(gate, direct_vm):
    source(direct_vm, [art()])
    for sequence in range(17):
        assert gate.observe(PROJECT, VERSION, sequence) == sequence + 1
    assert gate.get_history(PROJECT, VERSION, 1) == ""
    assert json.loads(gate.get_history(PROJECT, VERSION, 2))["sequence"] == "2"
    assert json.loads(gate.get_history(PROJECT, VERSION, 17))["sequence"] == "17"
    assert gate.get_history(PROJECT, "5.0", 17) == ""
    assert gate.get_history(PROJECT, VERSION, 18) == ""


@pytest.mark.parametrize("name,version", [("https://pypi.org", VERSION), (PROJECT, "../json"), (PROJECT, ">=3")])
def test_invalid_inputs_are_rejected_without_web(gate, direct_vm, name, version):
    with direct_vm.expect_revert():
        gate.observe(name, version, 0)


@pytest.mark.skipif(os.environ.get("PYPI_LIVE_EXAMPLES") != "1", reason="requires network access to PyPI")
@pytest.mark.parametrize("version,expected,decision", [
    ("2.32.0", "all_yanked", "blocked_yanked"),
    ("2.32.3", "available", "allowed"),
])
def test_live_pypi_payloads(gate, direct_vm, version, expected, decision):
    url = f"https://pypi.org/pypi/requests/{version}/json"

    def refresh():
        with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=15) as response:
            body = response.read().decode()
        source(direct_vm, package="requests", version=version, body=body)
        return json.loads(body)["urls"][0]

    artifact = refresh()
    assert gate.observe("requests", version, 0) == 1
    assert json.loads(gate.get_checkpoint("requests", version))["state"] == expected
    assert gate.artifact_gate("requests", version, artifact["filename"], artifact["digests"]["sha256"],
                              1, TIME, False) == decision
    refresh()
    assert direct_vm.run_validator() is True
