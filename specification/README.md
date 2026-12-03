# Claims

What Phala states about its confidential inference service, where the evidence for each statement is, and how
to check it. It describes the service reached at `inference.phala.com` and the Phala-operated workloads behind
it. [boundary.md](contracts/boundary.md) says what is outside.

Read in this order:

1. [concepts.md](concepts.md): the few ideas everything else builds on.
2. [data.md](data.md): what is protected, and what the operator can still see.
3. [contracts/](contracts/): the statements, by subject.
4. [flows.json](flows.json): the paths through the service, step by step. The site draws them.
5. [claims.json](claims.json): the same statements as data, with the evidence and the check for each.
6. [repos.json](repos.json): every repository involved, and whether its code can reach protected data.

## Levels

Every claim has one level. It says how the claim can be checked, not how important it is.

| Level | Meaning |
| --- | --- |
| `cryptographic` | Checkable from hardware quotes, signatures and hashes, without taking anyone's word. |
| `source` | True of public source code whose exact version a `cryptographic` claim pins. Checking it means reading that code. |
| `declared` | Not checkable from outside today. It is Phala's statement. |

A claim's `limits` say what it does not cover. A `declared` claim is listed so that it is clear what rests on
trust, not to make it look checked.

## Checking a claim

Each claim's `check` lists steps that use public data and standard tools: `gh attestation verify`, a TDX quote
verifier, `sha256sum`, and the renderer in
[confidential-models](https://github.com/Phala-Network/confidential-models). Nothing has to be taken from this
repository or its site on trust: they index the evidence and do not hold it.

## Not covered yet

- What each workload sends out of its CVM (logs, metrics) and to where. The destinations are in the measured
  compose, but no claim here describes them yet.
- Workloads that are served but not yet tracked in `confidential-models`. The live comparison lists them as
  `untracked`.

## Changes

These documents change when a release of a repository in `repos.json` changes what is true. Every commit that
changes this directory is a revision; the site lists them and keeps each one readable.
