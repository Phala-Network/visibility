# Boundary

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

What this model does not cover. Each item is here so that its absence elsewhere is not read as a guarantee.

## `boundary/hostnames`

This model covers requests that enter on a TEE-only hostname. The gateway CVM also answers on hostnames that are not TEE-only, which are dedicated entrances for specific customers and can route to deployments that are not attested.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- The hostname list and `middleware.tee_only_domains` in the gateway's measured compose

**Check**

1. Verify gateway/tee-only-hostname for the hostname you use.

**Limits**

- Whether a hostname is TEE-only is measured; what the other hostnames are used for is Phala's statement.

## `boundary/third-party-providers`

Some models are served by other confidential-inference providers. The gateway verifies each by that provider's own scheme before forwarding; their software is not released or tracked here.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- `providers` in <https://inference.phala.com/v1/models>
- <https://github.com/Dstack-TEE/private-ai-gateway/tree/main/docs/providers>

**Check**

1. Read the provider's verification document for what its verifier proves.

**Limits**

- What a provider's attestation proves differs by provider.

## `boundary/untracked-workloads`

Phala-operated workloads that are served but not yet in confidential-models are verified as TEEs by the gateway, and nothing more is claimed about their code.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- Sessions that tools/live.py reports as `untracked`

**Check**

1. Run tools/live.py.

**Limits**

- Until a workload is tracked, its compose hash is visible but not tied to public source.

## `boundary/other-components`

The control plane, the account and billing backend, and separate products for individual customers are not confidential and are not part of this model.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- gateway/control-plane-receives-no-content for what reaches the control plane
