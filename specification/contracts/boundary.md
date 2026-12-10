# Boundary

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

What this model does not cover. Each item is here so that its absence elsewhere is not read as a guarantee.

## `boundary/hostnames`

This model covers requests that enter on a TEE-only hostname. A hostname is TEE-only unless the gateway configuration lists it in `allow_non_tee_domains`. Requests on a listed hostname can route to deployments that are not attested and are outside this model.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- `allow_non_tee_domains` in the gateway's measured compose

**Check**

1. Verify gateway/tee-only-hostname for the hostname you use.

**Limits**

- Whether a hostname is TEE-only is measured; what the other hostnames are used for is Phala's statement.

## `boundary/third-party-providers`

On inference.phala.com and api.redpill.ai the gateway can hand some models to other confidential-inference providers. It verifies each by that provider's own scheme before forwarding; their software is not released or tracked here. A request that carries `"provider": {"only": ["phala"]}` stays on Phala's machines.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- `providers` in https://inference.phala.com/v1/models
- The receipt of a request: the `X-Receipt-Id` response header, then /v1/aci/receipts/RECEIPT_ID with the same API key. Its `upstream.verified` event names the session that served the request
- https://github.com/Dstack-TEE/private-ai-gateway/tree/main/docs/providers

**Check**

1. For a request of your own: send it with the `provider` field, fetch its receipt, and look up the session it names at /v1/aci/sessions/SESSION_ID. Its `verifier_id` must be `private-ai-verifier/phala-direct/v1` and its `endpoint` one of Phala's machines.
2. Read the provider's verification document for what its verifier proves.

**Limits**

- The `provider` field is applied by the control plane, which is not attested (boundary/other-components). The receipt, which the gateway writes, shows after the fact which machine served a request.
- What a provider's attestation proves differs by provider.

## `boundary/untracked-workloads`

Phala-operated workloads that are served but not yet in confidential-models are verified as TEEs by the gateway, and nothing more is claimed about their code.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- Sessions that tools/live.py reports as `untracked`

**Check**

1. Run tools/live.py as in gateway/upstream-in-accepted-release.

**Limits**

- Until a workload is tracked, its compose hash is visible but not tied to public source.

## `boundary/other-components`

The control plane and the account backend are not confidential and are not part of this model.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- gateway/control-plane-receives-no-content for what reaches the control plane
