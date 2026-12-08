# PyPI Release Gate

PyPI Release Gate records independently checked manifests of Python releases. A build system or deployment contract can ask whether the exact wheel or source archive named in its lock record is still listed with the expected SHA-256 and whether PyPI has yanked that file. The check is useful when the same version offers multiple platform wheels or when a pinned version remains visible after PyPI yanks it.

## What validators agree on

1. The contract normalizes the package name and requires the version reported by PyPI. It builds its URL from these inputs and the fixed PyPI host.
2. The leader and each validator independently request the release-specific JSON endpoint. Each derives the same expected representation: release existence and a sorted map from filename to `[sha256, yanked]`. Agreement covers every file, including its hash and yank flag. File ordering, project descriptions, download counts and yank reasons do not affect agreement.
3. A successful observation advances the release sequence and saves the full current manifest, its SHA-256 fingerprint and a summary of changes. Unavailable or malformed responses cannot refresh the observed state. A recognized PyPI 404 records a missing release.
4. The gate binds the decision to a sequence and minimum observation timestamp. It checks the chosen filename and digest before evaluating the yank flag. Only callers supplying an explicit override get `allowed_yanked_override`, and that override still requires a matching hash and a sufficiently recent checkpoint.

A successful read is a timestamped observation of public PyPI metadata. The consumer must still verify the SHA-256 of the downloaded bytes. PyPI is the source of the metadata. Validators independently agree on the observation, and the scope is file identity and yank status. [PyPI JSON API](https://docs.pypi.org/api/json/) · [Python file yanking specification](https://packaging.python.org/en/latest/specifications/file-yanking/) · [GenLayer Equivalence Principle](https://docs.genlayer.com/developers/intelligent-contracts/equivalence-principle)

## Interface

| Method | Result |
| --- | --- |
| `observe(project, version, expected_sequence)` | Permissionless write. Returns the next `u64` sequence. Pass `0` for a release without a checkpoint. Refresh an existing release with its current sequence. |
| `get_checkpoint(project, version)` | JSON with normalized identity, sequence, transaction timestamp, release state, file counts, manifest hash and change counts. Unobserved releases return sequence `"0"`. |
| `get_manifest(project, version)` | Current canonical JSON manifest or an empty string before the first observation. |
| `get_history(project, version, sequence)` | Summary JSON for one of the last 16 observations of that release, or an empty string when unavailable. The full manifest is kept for the latest checkpoint. |
| `artifact_gate(project, version, filename, sha256, expected_sequence, min_checked_at, allow_yanked)` | Decision for the exact lock entry. Sequence and minimum timestamp are `u64`. Use `allow_yanked=false` for ordinary CI. |

Release states are `available`, `partially_yanked`, `all_yanked`, `no_files`, `missing_release`, and `unobserved`. The gate returns `unobserved`, `checkpoint_changed`, `stale`, `missing_release`, `missing_artifact`, `digest_mismatch`, `blocked_yanked`, `allowed_yanked_override`, or `allowed`. An unyanked wheel can still pass when another file in the same release is yanked.

History counts additions, removals, changed digests, newly yanked files, and unyanked files relative to the previous observation. Digest and yank transitions are counted independently for filenames present in both manifests. On the first observation, currently listed files count as additions. The manifest hash covers the compact canonical JSON representation, including the existence flag. There is no administrator or automatic polling.

Use a bare PyPI project name and the exact published version, such as `2.32.3`, `1.0rc1`, or `1.0.post1`. The contract supports normalized ASCII PEP 440 version syntax up to 80 characters. It uses the published version as the identity and does not equate different spellings such as `1.0` and `1.0.0`. Responses are limited to 512 KiB and 256 files per release. A response exceeding the limits leaves the previous checkpoint intact.

## Try it in GenLayer Studio

Load [`contracts/pypi_release_gate.py`](contracts/pypi_release_gate.py), deploy with no constructor arguments, and select **Full Consensus**. On a fresh deployment:

1. Call `observe("requests", "2.32.0", 0)` and wait for finalization. The checkpoint should show `all_yanked` for the example below.
2. Call `observe("requests", "2.32.3", 0)`. The checkpoint should show `available`.
3. Call `artifact_gate` for each wheel using sequence `1`, minimum timestamp `0` and `allow_yanked=false`.

| Version | Wheel | SHA-256 | Expected |
| --- | --- | --- | --- |
| [2.32.0](https://pypi.org/pypi/requests/2.32.0/json) | `requests-2.32.0-py3-none-any.whl` | `f2c3881dddb70d056c5bd7600a4fae312b2a300e39be6a118d30b90bd27262b5` | `blocked_yanked` |
| [2.32.3](https://pypi.org/pypi/requests/2.32.3/json) | `requests-2.32.3-py3-none-any.whl` | `70761cfe03c773ceb22aa2f671b4757976145175cdfca038c02654d061d6dcc6` | `allowed` |

The expected states came from the public API on 8 December 2026. For CI, read finalized state and use a meaningful `min_checked_at` based on your allowed observation age.

### Verified Studio Dev deployment

[Contract `0x0b08eDc8F09c078ff7eA13DE200054372C1A306C`](https://explorer-studio-next.genlayer.com/address/0x0b08eDc8F09c078ff7eA13DE200054372C1A306C) · [Finalized deployment](https://explorer-studio-next.genlayer.com/tx/0xd8f06f7ae3e1c41b2bd2000718932ca60cb141a33f1694edff315487c9d45bcd)

On 8 December 2026, Studio Dev ran both observations with **Normal (Full Consensus)**. The [2.32.0 observation](https://explorer-studio-next.genlayer.com/tx/0xb570c2bc301155230ab6043bd886896499d37201329e0e59d58af9d5a3abe918) and [2.32.3 observation](https://explorer-studio-next.genlayer.com/tx/0xc59b38c14ed394b236d4940acc61f597c62f98d84162aa81c00d1f3dff163761) finalized successfully. Finalized reads confirmed the wheel decisions above and the `digest_mismatch`, `checkpoint_changed`, `stale`, and `allowed_yanked_override` branches. Both releases have a checkpoint and a history entry at sequence `1`.

## Verify locally

With Python 3.12 or later, run:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
genvm-lint check contracts/pypi_release_gate.py
```

Set `PYPI_LIVE_EXAMPLES=1` to run the two additional public API tests. They fetch data again for the validator and use GenLayer Direct Mode to run the contract. The other tests cover mixed yank status, digest mismatch, yank and unyank transitions, retired files, unavailable APIs, replay and backward time rejection, history expiry, and agreement on normalized manifests.
