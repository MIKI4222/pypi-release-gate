# GenLayer Portal · Intelligent Contracts

**Title:** PyPI Release Gate — consensus checkpoints for hash-pinned dependencies

**Description:** PyPI Release Gate helps CI and deployment tooling check whether the exact wheel or source distribution in a lockfile is still listed with the expected SHA-256 and whether PyPI has yanked it. GenLayer validators independently fetch the public release endpoint and agree on a canonical manifest of filenames, digests and yank flags. The contract retains the latest manifest and 16 checkpoint summaries per release, including file additions, removals and yank transitions. A consumer can require a matching checkpoint sequence and a recent observation. The test suite verifies consensus on equivalent responses, disagreement on changed artifact evidence, and decisions for live PyPI examples.

**Evidence:** [Studio Dev contract](https://explorer-studio-next.genlayer.com/address/0x0b08eDc8F09c078ff7eA13DE200054372C1A306C) · [Finalized observation for yanked requests 2.32.0](https://explorer-studio-next.genlayer.com/tx/0xb570c2bc301155230ab6043bd886896499d37201329e0e59d58af9d5a3abe918) · [Finalized observation for available requests 2.32.3](https://explorer-studio-next.genlayer.com/tx/0xc59b38c14ed394b236d4940acc61f597c62f98d84162aa81c00d1f3dff163761)
