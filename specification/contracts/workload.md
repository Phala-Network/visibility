# Model workloads

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

A model workload is the second hop: a confidential VM that runs an inference engine and its supporting containers from one Docker Compose file. The source of those files, and the releases that tie a compose hash to source, are in <https://github.com/Phala-Network/confidential-models>.

## `workload/compose-in-accepted-release`

The compose hash the gateway verified for a tracked CVM is the hash that an accepted release of its workload renders for that CVM.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- <https://inference.phala.com/v1/aci/sessions> (compose_hash, endpoint)
- <https://github.com/Phala-Network/confidential-models> tags and accepted-releases.json

**Check**

1. Verify gateway/measured-compose, so that the session list is the attested gateway's.
2. Find the sessions whose endpoint is one of the workload's domains.
3. At each accepted tag, run `python3 tools/render.py hash <workload>` and compare. tools/live.py in this repository does this for every workload.

**Limits**

- The CVM's quote is verified by the gateway, not by you: a model workload does not serve its attestation without a credential.
- Covers CVMs the gateway has a session with at the time you look.

## `workload/hash-reproducible`

A release's compose hashes can be recomputed from its tagged source with the Python standard library alone.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- <https://github.com/Phala-Network/confidential-models> at the release tag: workloads/<workload>/, pre-launch/, tools/render.py

**Check**

1. Clone at the tag.
2. `python3 tools/render.py render <workload> --out out` and `sha256sum out/<workload>/app-compose.*.json`.
3. Compare with the release's measurements.json.

## `workload/release-signed`

A release's files were produced by the release workflow at that tag, on a GitHub-hosted runner, and are recorded in a public transparency log.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- Release assets and their attestations
- <https://github.com/Phala-Network/confidential-models/blob/main/.github/workflows/release-publish.yml>

**Check**

1. `gh attestation verify measurements.json -R Phala-Network/confidential-models --cert-identity-regex '^<https://github.com/Phala-Network/confidential-models/\.github/workflows/release-publish\.yml@refs/tags/<workload>/'> --deny-self-hosted-runners`

**Limits**

- Rests on GitHub Actions' identity tokens and on Sigstore.
- The signature shows the release was published, not that it is still accepted. See supply-chain/accepted-list.

## `workload/measured-settings`

Each tracked CVM's measured settings have secure time on, logs not public, attestation data public, and no environment variable name that grants shell access; its pre-launch script is pinned by hash.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- app-compose.<cvm>.json of the release
- <https://github.com/Phala-Network/confidential-models/blob/main/tools/policy.json>

**Check**

1. Read the fields in app-compose.<cvm>.json, whose SHA-256 is the compose hash.
2. `python3 tools/render.py check <workload>` at the tag applies the same rules.

**Limits**

- The values of sealed environment variables are not measured, only their names.

## `workload/images-pinned`

Every container image a tracked CVM runs is named by sha256 digest in its measured compose.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- docker-compose.<cvm>.yaml and measurements.json of the release

**Check**

1. Read `images` in measurements.json, or the `image:` lines of the compose.

**Limits**

- A digest fixes which image runs. It does not say what the image was built from. See workload/image-provenance.

## `workload/image-provenance`

For each image, a release records either a build attestation that was verified, with the repository, workflow, ref and commit it names, or null.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `images[].provenance` in measurements.json
- <https://github.com/Phala-Network/confidential-models/blob/main/tools/policy.json>

**Check**

1. For an image with a recorded provenance: `gh attestation verify oci://<repository>@<digest> -R <recorded repository> --deny-self-hosted-runners`.

**Limits**

- A null entry means no attestation was verified, not that the image is suspect.
- Upstream images whose publishers attest in other ways (haproxy, alloy) are not checked.

## `workload/phala-images-from-public-source`

The images Phala builds (sglang, phala-inference-guard, cvm-log-collector) are built from the public source commits their releases name.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- Each image repository's release notes

**Limits**

- These images are built and pushed by hand, so there is nothing to verify beyond the release notes. Each repository has an open proposal to build in CI and attest; when one lands, that image's provenance entry stops being null and this claim narrows.

## `workload/weights-revision`

A tracked CVM downloads model weights at the Hugging Face revision its measured compose names, and where the compose lists file hashes, refuses to start if a file differs.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- docker-compose.<cvm>.yaml of the release: the download commands and the hash check
- `model_revisions` in measurements.json

**Check**

1. Read the download services and the serving container's entrypoint in the compose.

**Limits**

- The platform does not hash-verify weights. Integrity of a revision rests on Hugging Face unless the compose checks file hashes itself.

## `workload/gpu-evidence`

The gateway accepted NVIDIA attestation evidence for the CVM's GPU, bound to the same nonce as the CPU quote.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `gpu_attested` and `gpu_*` fields of the session at /v1/aci/sessions

**Check**

1. Read the session's claims.

**Limits**

- In the gateway's words, this does not authenticate GPU identity or bind the GPU to the serving CPU TEE.
