# Gateway

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

The gateway is the first hop: the confidential VM a client connects to. It terminates TLS inside the CVM, verifies the upstream workload and forwards the request. Its source is public at <https://github.com/Dstack-TEE/private-ai-gateway>, and the launcher that builds it inside the CVM at <https://github.com/redpill-ai/private-ai-launcher>.

## `gateway/measured-compose`

The gateway CVM runs the app-compose of a published gateway release. That compose pins the launcher image by digest and the gateway source by commit.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- <https://inference.phala.com/v1/aci/attestation?nonce=<fresh>>
- Releases tagged gateway-prod-* of Dstack-TEE/private-ai-gateway: measurements.json, app_compose.json

**Check**

1. Fetch the attestation with a fresh nonce and verify the TDX quote and its collateral.
2. Replay the event log into RTMR0-3 and compare with the quote.
3. Check that SHA-256 of the reported app_compose equals the compose-hash event.
4. Compare the measurements with the release's measurements.json, and the TLS key the server presented with the one the report binds.
5. The gateway's own tool does the comparison: <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/gateway-measurements.md>

**Limits**

- The release assets are attached by a maintainer and are not signed.
- The launcher image is built reproducibly but carries no build attestation yet; checking it means rebuilding it.

## `gateway/tee-only-hostname`

On inference.phala.com the gateway serves only models with an attested deployment, and requires upstream verification for every inference request whatever the client asks.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `allow_non_tee_domains` in the gateway configuration inside the measured app_compose: every hostname it does not list is TEE-only
- `service_capabilities.tee_only` in the attestation report requested through that hostname

**Check**

1. Verify gateway/measured-compose.
2. Request the attestation report through the hostname you connect to and confirm `service_capabilities.tee_only` is true.
3. Read the gateway configuration in the reported app_compose and confirm `allow_non_tee_domains` does not list that hostname.
4. What the setting enforces: <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/configuration-reference.md#tee-only-hostnames>

**Limits**

- The same CVM can answer on hostnames that `allow_non_tee_domains` lists. See boundary/hostnames.
- It says an upstream is an attested TEE, not which code that TEE runs. See workload/compose-in-accepted-release.

## `gateway/verify-before-forward`

Before forwarding a request that requires verification, the gateway verifies the upstream's quote and binds the connection to a key in it. A failed check stops the request before the upstream receives the prompt.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- Gateway source at the commit pinned in the measured compose
- <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#how-privacy-is-enforced>
- <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/providers/phala-direct/verification.md>

**Check**

1. Verify gateway/measured-compose to learn the source commit.
2. Read the forwarding path and the Phala verifier at that commit.

**Limits**

- Attestation identifies the code; it does not prove the code is free of bugs.

## `gateway/control-plane-receives-no-content`

The control plane, which is not confidential, receives no prompt or response. It receives a hash of the API key, the requested model, routing options, numeric request features, usage and status.

**Level:** `source`. True of public source that a cryptographic claim pins. Check by reading it.

**Evidence**

- <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#what-leaves-the-request-path>
- <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/control-plane-contract.md>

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

- <https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#what-leaves-the-request-path>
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

- <https://inference.phala.com/v1/aci/sessions>
- <https://github.com/Phala-Network/confidential-models>: each workload's accepted-releases.json
- The hourly comparison in this repository (tools/live.py)

**Check**

1. Run tools/live.py against a clone of confidential-models: it compares every Phala session's attested compose hash with the accepted releases.

**Limits**

- The gateway does not enforce this itself today. It takes its list of upstreams, and any compose hash it should require of them, from a service outside the CVM, so that list is not in the gateway's quote.
- The comparison finds a mismatch after the fact, within the hour, for CVMs the gateway currently has a session with. It does not prevent one.
- Sessions of workloads not yet in confidential-models are reported as untracked, not checked.
