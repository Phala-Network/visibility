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

A tracked CVM gets its keys from Phala's dstack key management service, identified by the key in the measured `key_provider_id`. The service releases a CVM's keys only to that CVM's identity.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- `kms` in measurements.json, when the workload's compose names a key provider
- `claims.extra.kms_root_ca_public_key` of the session at /v1/aci/sessions

**Limits**

- The service is operated by Phala and is not decentralised. How it is run is Phala's statement.
- A workload whose compose names no key provider has null there; the key service is then identified only by what the gateway reports.
