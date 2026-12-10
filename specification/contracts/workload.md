# Model workloads

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

A model workload is the second hop: a confidential VM that runs an inference engine and its supporting containers from one Docker Compose file. The source of those files, and the releases that tie a compose hash to source, are in https://github.com/Phala-Network/confidential-models.

## `workload/compose-in-accepted-release`

The compose hash the gateway verified for a tracked CVM is the hash that an accepted release of its workload renders for that CVM.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- https://inference.phala.com/v1/aci/sessions, and /v1/aci/sessions?model=MODEL_ID for the sessions that serve one model: each session's `endpoint` (an https:// origin) and `claims.extra.compose_hash`
- https://inference.phala.com/v1/aci/sessions/SESSION_ID: the evidence the gateway verified for that session, which holds the CVM's quote, event log and app-compose
- https://github.com/Phala-Network/confidential-models tags and accepted-releases.json

**Check**

1. Verify gateway/measured-compose, and read the session list over a connection pinned to the attested TLS key, so that it is the attested gateway's.
2. Find the sessions whose `endpoint` is https:// followed by one of the workload's domains, check that `claims.extra.app_id` is that domain's app, and read `claims.extra.compose_hash`.
3. Verify the CVM's quote yourself. In a session's `evidence.data` (a data URL; the decoded JSON has the SHA-256 `evidence.digest`), verify `intel_quote` as in gateway/measured-compose, replay the `imr` 3 events of `info.tcb_info.event_log` into bytes 520-568 of the quote, and compare the `compose-hash` and `app-id` payloads with the session's claims. Bytes 568-600 of the quote are SHA-256 of the 20 bytes of `signing_address` followed by the 32 bytes of `tls_cert_fingerprint`; connect to the endpoint with that key pinned (`curl --pinnedpubkey`) to see that the CVM holds it.
4. At each accepted tag, run `python3 tools/render.py hash WORKLOAD` and compare. tools/live.py in this repository does this for every workload.

**Limits**

- You verify the quote the gateway obtained, made for the gateway's nonce. A model workload serves its attestation only with a credential, so you cannot challenge it with a nonce of your own.
- Covers CVMs the gateway has a session with at the time you look.
- `compose_hash_verified` in a session means the hash was verified to be the one in the CVM's quote. It does not mean the hash is an accepted one.

## `workload/hash-reproducible`

A release's compose hashes can be recomputed from its tagged source with the Python standard library alone.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- https://github.com/Phala-Network/confidential-models at the release tag: workloads/WORKLOAD/, pre-launch/, tools/render.py

**Check**

1. Clone at the tag.
2. `python3 tools/render.py render WORKLOAD --out out`, then the SHA-256 of each out/WORKLOAD/app-compose.*.json (`sha256sum`, or `shasum -a 256` on macOS).
3. Compare with the release's measurements.json.

## `workload/release-signed`

A release's files were produced by the release workflow at that tag, on a GitHub-hosted runner, and are recorded in a public transparency log.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- Release assets and their attestations
- https://github.com/Phala-Network/confidential-models/blob/main/.github/workflows/release-publish.yml

**Check**

1. `gh attestation verify measurements.json -R Phala-Network/confidential-models --cert-identity https://github.com/Phala-Network/confidential-models/.github/workflows/release-publish.yml@refs/tags/TAG --deny-self-hosted-runners`, with TAG the release tag, such as all-minilm-l6-v2/2026-12-07. Exit status 0 means verified; add `--format json` to see who signed.

**Limits**

- Rests on GitHub Actions' identity tokens and on Sigstore.
- The signature shows the release was published, not that it is still accepted. See supply-chain/accepted-list.

## `workload/measured-settings`

Each tracked CVM's measured settings have secure time on, KMS enabled, logs not public, attestation data public, and no environment variable name that grants shell access; where it uses a pre-launch script, that script is pinned by hash.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- app-compose.<app_id>.json of the release
- https://github.com/Phala-Network/confidential-models/blob/main/tools/policy.json

**Check**

1. Read the fields in app-compose.<app_id>.json, whose SHA-256 is the compose hash.
2. `python3 tools/render.py check WORKLOAD` at the tag applies the same rules.

**Limits**

- The values of sealed environment variables are not measured, only their names.

## `workload/images-pinned`

Every container image a tracked CVM runs is named by sha256 digest in its measured compose.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- docker-compose.<app_id>.yaml and measurements.json of the release

**Check**

1. Read `images` in measurements.json. In the compose, the digests are on the lines that define each image (the `x-...-image` anchors that the `image:` lines refer to).

**Limits**

- A digest fixes which image runs. It does not say what the image was built from. See workload/image-provenance.

## `workload/image-provenance`

For each image, a release records either a build attestation that was verified, with the repository, workflow, ref and commit it names, or null.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `images[].provenance` in measurements.json
- https://github.com/Phala-Network/confidential-models/blob/main/tools/policy.json

**Check**

1. For an image with a recorded provenance: `gh attestation verify oci://REPOSITORY@DIGEST -R RECORDED_REPOSITORY --cert-identity https://github.com/RECORDED_REPOSITORY/WORKFLOW@REF --deny-self-hosted-runners`, with the values from that image's entry and its `provenance`, and check that the commit the signature names equals `provenance.commit`. Without `--cert-identity`, any workflow in that repository would pass.

**Limits**

- A null entry is a third-party image: no attestation was verified, which does not mean the image is suspect.
- A release cannot be made with an image Phala or dstack builds unless its attestation verifies.

## `workload/phala-images-from-public-source`

The images Phala builds (sglang, phala-inference-guard, pig-tail, cvm-log-collector, kev) are built from the public source commits their releases name.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- Each image repository's release notes
- Each repository's image workflow, which builds at a release tag and attests the digest

**Limits**

- The image workflows build and attest in CI at release tags. Tracked workloads that use these images carry verified build attestations in measurements.json and are covered by workload/image-provenance.
- Older images published before the CI workflows were added were built and pushed by hand and carry no attestation.

## `workload/weights-revision`

Take an observed app whose attested compose hash matches a signed release. If that release's measurements.json lists `weights`, its compose holds each weight set's file manifest, and the serving container's entrypoint checks, on every start and before the engine runs, that the model directory holds exactly the listed files with the listed SHA-256. If it does not, the release pins a Hugging Face revision and is held only to the file checks its own compose makes.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- docker-compose.<app_id>.yaml of the release: the download and check services and the serving container's entrypoint
- `weights` in measurements.json (repository, revision, manifest asset, manifest_sha256) and the manifest asset; releases from before list `model_revisions` instead

**Check**

1. Match each app's attested compose hash to the releases that give that app this hash; what a release states holds only for the apps whose hash matches it.
2. Read the services that download and check weights and the serving container's entrypoint in that release's compose.
3. For a release with `weights`: the manifest asset's SHA-256 equals `manifest_sha256`, and the asset equals the manifest embedded in each app's compose.
4. Rebuild each manifest: every line's SHA-256 equals the file at that path in the Hugging Face repository at that revision (the Hugging Face API lists a large file's SHA-256 as its LFS oid).

**Limits**

- The content of a revision is as Hugging Face holds it.
- A privileged container is not bound by the read-only mount of the model directory.
- What an earlier release of the same app left on its persistent disk is trusted.
- Which files the engine reads for a given request, and whether a file changes after the start check, are outside this claim.

## `workload/gpu-evidence`

For a CVM with GPUs, the gateway verified dstack's boot-time GPU attestation in RTMR3 (bound to the CPU TDX quote) covering every attested GPU in confidential-computing or Protected PCIe mode with secure boot on and debug disabled; for a CPU-only CVM, it rejected any GPU evidence.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `claims.gpu_attested` and `claims.extra.gpu_boot_attestation`, `claims.extra.num_gpus`, and the supplemental runtime NRAS fields (`gpu_verified`, `gpu_arch`) of the session at /v1/aci/sessions
- https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/providers/phala-direct/verification.md

**Check**

1. Verify gateway/measured-compose, then read `claims.gpu_attested`, `claims.extra.num_gpus` and `claims.extra.gpu_boot_attestation` in the session at /v1/aci/sessions.

**Limits**

- Boot-time GPU attestation binds the GPUs to the serving CVM's quote, though it does not prove which individual GPU served a specific request.
- Runtime NVIDIA NRAS evidence (`gpu_verified`) is recorded as a supplemental claim and is not bound to the serving CPU TEE.
- A workload that runs on CPU only has `num_gpus` 0 and `gpu_boot_attestation` null; this claim does not apply to it.
