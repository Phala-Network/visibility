# Platform

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

What sits under every workload: the hardware evidence, the dstack OS image and the key management service.

## `platform/os-image`

A tracked CVM boots the dstack OS image its release names, a production (non-development) image.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `os` in measurements.json
- `claims.extra.os_image_hash`, `claims.extra.os_image_version` and `claims.os_known_good` of the session at /v1/aci/sessions
- https://github.com/Dstack-TEE/meta-dstack

**Check**

1. Compare the session's `claims.extra.os_image_hash` with `os.os_image_hash` in the release's measurements.json.

**Limits**

- Verified by the gateway from the CVM's quote, not directly.

## `platform/tcb`

The CVM's platform TCB was up to date when the gateway verified it, and the TD is not in debug mode.

**Level:** `cryptographic`. Checkable from quotes, signatures and hashes.

**Evidence**

- `claims.tcb_up_to_date`, `claims.extra.tcb_status` and `claims.extra.tdx_debug_mode` of the session

**Check**

1. Read the session's claims.

**Limits**

- A point-in-time result, refreshed when the gateway re-verifies.

## `platform/kms`

A tracked CVM gets its keys from a dstack key management service identified in its measured app-compose (either an on-chain KMS on Base/Ethereum whose app contract governs allowed compose hashes, or Phala's off-chain KMS). The service releases a CVM's keys only to that CVM's identity.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- `key_provider_id` in the release's app-compose.<app_id>.json and `tools/kms.json` in confidential-models
- `claims.extra.kms_root_ca_public_key` and `claims.extra.app_id` of the session at /v1/aci/sessions

**Limits**

- The KMS instances are operated by Phala and are not decentralised. How they are operated is Phala's statement.
- Workloads on an on-chain KMS (`base`, `fast-eth`, `eth`) record allowed compose hashes in their on-chain app contract; workloads on the off-chain `phala` KMS rely on Phala's off-chain key service.
