# Supply chain

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

How a change to a workload becomes an accepted release, and who can make one.

## `supply-chain/release-workflow`

The release workflow renders, verifies image provenance, signs and publishes, and does nothing else. It runs only for a tag whose commit is on the main branch, and never republishes a release.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- https://github.com/Phala-Network/confidential-models/blob/main/.github/workflows/release.yml
- https://github.com/Phala-Network/confidential-models/blob/main/.github/workflows/release-publish.yml

**Check**

1. Read both workflow files at the release tag. The attestation of workload/release-signed names the exact file and commit that ran.

## `supply-chain/actions-pinned`

The workflows reference third-party actions by commit, not by a tag that can move.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- https://github.com/Phala-Network/confidential-models/tree/main/.github/workflows

**Check**

1. Read the `uses:` lines.

## `supply-chain/accepted-list`

Which releases stand is one list signed on the main branch. It states the compose hash of every accepted release, and its sequence rises by exactly one with every change.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- https://github.com/Phala-Network/confidential-models: accepted-releases.json at the root, and its attestation
- https://github.com/Phala-Network/confidential-models/blob/main/tools/accepted.py

**Check**

1. `gh attestation verify accepted-releases.json -R Phala-Network/confidential-models --cert-identity https://github.com/Phala-Network/confidential-models/.github/workflows/accepted-releases.yml@refs/heads/main --deny-self-hosted-runners`. Exit status 0 means verified.
2. `python3 tools/accepted.py check` in a clone with its tags recomputes every compose hash in the list from the tagged source.
3. Keep the highest sequence you have seen and refuse a lower one.

**Limits**

- Someone who can keep you from seeing a newer list can make you rely on an older one.

## `supply-chain/who-can-change`

Changes to confidential-models reach the main branch only through a pull request, and the branch cannot be deleted or force-pushed.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- The repository's branch rules

**Check**

1. `gh api repos/Phala-Network/confidential-models/rules/branches/main`

**Limits**

- No approving review is required: one maintainer can merge their own pull request, and with it change what is accepted. Every such change is public and stays in the history.
