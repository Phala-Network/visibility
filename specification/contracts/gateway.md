# Gateway

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

The gateway is the first hop: the confidential VM a client connects to. It terminates TLS inside the CVM, verifies the upstream workload and forwards the request. Its source is public at https://github.com/Dstack-TEE/private-ai-gateway, and the launcher that builds it inside the CVM at https://github.com/redpill-ai/private-ai-launcher.

## `gateway/measured-compose`

The gateway CVM you connect to runs one app-compose, named by its hash in the hardware attestation. That compose pins the launcher image by digest and the gateway source by commit.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- https://inference.phala.com/v1/aci/attestation?nonce=NONCE, with NONCE 32 random bytes in hex that you chose
- The launcher image and the gateway source that the compose pins: redpill-ai/private-ai-launcher and Dstack-TEE/private-ai-gateway

**Check**

1. Fetch the attestation with a fresh nonce. Verify the TDX quote in `attestation.evidence` with a TDX quote verifier, including its collateral (TCB info, QE identity, revocation lists). https://github.com/Phala-Network/dcap-qvl is one such verifier; its Python package's `get_collateral_and_verify(quote)` fetches the collateral from Intel and verifies both. The collateral is signed by Intel, so it may come from any server. Checking only the quote's signature chain by hand leaves the collateral unchecked.
2. Nonce: SHA-256 of the exact bytes `{"keyset_digest":"DIGEST","nonce":"NONCE","purpose":"aci.report_data.v1"}`, with DIGEST the `workload_keyset_digest` at the top level of the response as it appears, including its `sha256:` prefix, must equal `attestation.report_data` and the first 32 bytes of the quote's report data. The other 32 bytes are zero. https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/e2ee-v2.1-migration.md gives the full procedure.
3. TLS key: SHA-256 of the DER public key (SPKI) of the certificate you connected to must equal `attestation.evidence.downstream_tls_binding.spki_sha256`. With openssl: `openssl s_client -connect inference.phala.com:443 </dev/null 2>/dev/null | openssl x509 -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha256`. That shows the key of one connection; read the session list and anything else you rely on over a connection pinned to this key, for example `curl --pinnedpubkey "sha256//$(echo SPKI_SHA256 | xxd -r -p | base64)"`, which refuses any other key.
4. `attestation.evidence.event_log` is a JSON string holding a list of events. Replay them into RTMR0-3 (each event extends its register `imr`: new = SHA-384(old || digest)) and compare with the quote. For each RTMR3 event also check that its `digest` is SHA-384 of `event_type` as 4 bytes little-endian, `:`, the `event` name, `:` and the bytes of `event_payload` (hex); only then is the payload bound to the quote. The event format is dstack's; a port is in the gateway repository at clients/verifier-ts/src/dstack-event-log.ts.
5. Check that SHA-256 of `attestation.evidence.app_compose` equals the compose-hash event.
6. Check the launcher image's build provenance: `gh attestation verify oci://LAUNCHER_IMAGE --repo redpill-ai/private-ai-launcher --signer-workflow redpill-ai/private-ai-launcher/.github/workflows/build-image.yml --deny-self-hosted-runners`, with LAUNCHER_IMAGE the launcher image the compose names (`app.launcher_image` in a release's measurements.json).
7. The gateway project's own verifier runs the quote, nonce and TLS-key checks in one command: `pap verify https://inference.phala.com --accept-compose COMPOSE_HASH` (https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/quickstart.md). Use it to cross-check your own result, not in place of it.

**Limits**

- The launcher's build provenance names the source that built the image. Checking that the image is exactly what that source builds means rebuilding it.
- Which compose it is, is this claim. Who may change it is gateway/compose-allowed-onchain; whether it is published is gateway/compose-released.

## `gateway/compose-allowed-onchain`

The compose hash the gateway runs is allowed by its app contract on Base. Only that contract's owner, a Safe that needs 2 of its 3 keys, can allow or remove a hash.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- The `app-id` event in the gateway's attestation: it is the address of the app contract on Base
- The contract's `allowedComposeHashes(bytes32)` and `owner()`, and the Safe's `getThreshold()` and `getOwners()`

**Check**

1. Verify gateway/measured-compose and take the payloads of its `app-id` and `compose-hash` events.
2. `cast call 0xAPP_ID 'allowedComposeHashes(bytes32)(bool)' 0xCOMPOSE_HASH --rpc-url RPC` must print `true`. RPC is any Base node, for example https://mainnet.base.org; `cast` is Foundry's tool, and any JSON-RPC `eth_call` does the same.
3. `cast call 0xAPP_ID 'owner()(address)' --rpc-url RPC` prints the owner. On that address, `'getThreshold()(uint256)'` must print 2 and `'getOwners()(address[])'` three addresses.

**Limits**

- The contract lists the hashes that dstack's key management service gives this app's keys to. What that service is trusted for is platform/kms.
- It shows the state when you look. The owner can allow another hash later; the contract's `ComposeHashAdded` and `ComposeHashRemoved` events are its history.
- Who holds the Safe's three keys is Phala's statement.

## `gateway/compose-released`

The compose hash the gateway runs on inference.phala.com belongs to a published gateway release, and so does every hash added to its app contract since 2026-12-03.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- Releases of Dstack-TEE/private-ai-gateway tagged gateway-stable-* and gateway-rapid-* (earlier ones gateway-prod-*): measurements.json, app_compose.json
- `ComposeHashAdded(bytes32)` events of the app contract on Base, from block 65374500 (2026-12-03 02:34 UTC)

**Check**

1. Find the gateway release (tags gateway-stable-* and gateway-rapid-*, earlier gateway-prod-*; `gh release list -R Dstack-TEE/private-ai-gateway`) whose measurements.json `app.compose_hash` equals the compose-hash event. Then compare: `app.app_id` with the app-id event; `kms.ca_public_key` with `id` in the key-provider event, whose payload is hex-encoded JSON; `os.image_hash` with the os-image-hash event; `os.mrtd` and `os.rtmr0`-`rtmr2` with the quote; `tls` for the hostname with the TLS key. The gateway's own tool compares measurements only, not the quote, the nonce or the TLS key: https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/gateway-measurements.md
2. Check that the release's files are the ones it published: `gh release verify TAG -R Dstack-TEE/private-ai-gateway`, then `gh release verify-asset TAG FILE -R Dstack-TEE/private-ai-gateway` for measurements.json, app_compose.json and docker-compose.yml. GitHub signs this attestation for an immutable release; it names the tag, its commit and each asset's SHA-256. `gh attestation verify` finds nothing for these files, because they are not build outputs.
3. Read the hashes added since that block: `H=$(cast block-number --rpc-url RPC); f=65374500; while [ $f -le $H ]; do t=$((f+49999)); cast logs --address 0xAPP_ID --from-block $f --to-block $((t<H?t:H)) 'ComposeHashAdded(bytes32)' --rpc-url RPC; f=$((f+50000)); done`. It asks for 50,000 blocks at a time, which https://base-rpc.publicnode.com accepts. The `data` of each event is a hash, and each must be the `app.compose_hash` of a release.

**Limits**

- The release attestation shows that the files are the ones the release published. It does not show how their values were produced: a maintainer extracts them from an attestation report and attaches them. Releases published before immutable releases were enabled (gateway-prod-2026-11-21 and earlier, and gateway-rapid-2026-12-01) have none.
- It starts on 2026-12-03 and is not extended backwards: a hash allowed before then need not have a release. The contract answers whether one given hash is allowed; listing every allowed hash takes its whole event history.
- A maintainer publishes the release when the hash is added. Nothing on-chain ties the two together.

## `gateway/tee-only-hostname`

On inference.phala.com the gateway serves only models with an attested deployment, and requires upstream verification for every inference request whatever the client asks.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `service_capabilities.tee_only` in the attestation report requested through that hostname
- The gateway's static setting `allow_non_tee_domains`, whose default is empty: every hostname it does not list is TEE-only

**Check**

1. Verify gateway/measured-compose.
2. Request the attestation report through the hostname you connect to and confirm `service_capabilities.tee_only` is true. The report is produced by the measured gateway, so this is its own statement about that hostname.
3. What the setting enforces: https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/configuration-reference.md#tee-only-hostnames

**Limits**

- The same CVM can answer on hostnames that `allow_non_tee_domains` lists. See boundary/hostnames.
- It says an upstream is an attested TEE, not which code that TEE runs. See workload/compose-in-accepted-release.

## `gateway/verify-before-forward`

Before forwarding a request that requires verification, the gateway verifies the upstream's quote and binds the connection to a key in it. A failed check stops the request before the upstream receives the prompt.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- Gateway source at the commit pinned in the measured compose
- https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#how-privacy-is-enforced
- https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/providers/phala-direct/verification.md

**Check**

1. Verify gateway/measured-compose to learn the source commit.
2. Read the forwarding path and the Phala verifier at that commit.

**Limits**

- Attestation identifies the code; it does not prove the code is free of bugs.

## `gateway/control-plane-receives-no-content`

The control plane, which is not confidential, receives no prompt or response. It receives a hash of the API key, the requested model, routing options, numeric request features, usage and status.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#what-leaves-the-request-path
- https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/control-plane-contract.md

**Check**

1. Verify gateway/measured-compose to learn the source commit.
2. Read the three message types the table names at that commit.

**Limits**

- The requested model name and the caller's routing object are forwarded as sent; do not put secrets in them.
- The control plane can tell when two requests share a cache key or an opening, though not what it is.

## `gateway/no-content-in-logs`

The gateway does not log prompts, completions or upstream error text.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#what-leaves-the-request-path
- tests/middleware_completion.rs at the pinned commit, which plants a marker in upstream error text and fails if it reaches a log line or usage report

**Check**

1. Verify gateway/measured-compose to learn the source commit.
2. Read the test and the logging calls at that commit.

**Limits**

- An error line can name the requested model or the request host.

## `gateway/upstream-in-accepted-release`

Every Phala-operated CVM the gateway forwards to runs a compose from an accepted release of its workload.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- https://inference.phala.com/v1/aci/sessions
- https://github.com/Phala-Network/confidential-models: accepted-releases.json
- The hourly comparison in this repository (tools/live.py)

**Check**

1. Clone https://github.com/Phala-Network/confidential-models with its tags and this repository, then run `python3 tools/live.py --models PATH_TO_THE_CLONE`. It compares every Phala session's attested compose hash with the accepted releases and exits 1 when one differs.

**Limits**

- Gateway-side enforcement (`accepted_releases` static config and `/v1/accepted-releases`) is implemented in Dstack-TEE/private-ai-gateway, but is not yet enabled on the production gateway while workloads finish migrating; until then the gateway still takes its upstream list from a service outside the CVM.
- The hourly comparison finds a mismatch after the fact, within the hour, for CVMs the gateway currently has a session with. It does not prevent one.
- Sessions of workloads not yet in confidential-models are reported as untracked, not checked.
