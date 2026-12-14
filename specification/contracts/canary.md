# Canary requests

<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->

Decoy AWS keys that travel in requests to Phala's machines. Nobody who handles requests honestly uses a key found in one, so a use shows that a request was read and kept somewhere on its way. Everything here is Phala's own record; the way to check it without trusting Phala is to put a decoy key of your own in your requests.

## `canary/requests-seeded`

Every hour Phala's canary system sends each model on Phala's machines that takes text a request carrying a decoy AWS key, through inference.phala.com with `"provider": {"only": ["phala"]}` and an ordinary API key, as a customer would. A key travels only in the requests of one model on one day, and stays able to be traced for 180 days.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- canary.json on this site: the models covered, each one's last successful probe, and the last 30 days
- Each probe request's receipt, which names the session and the machine that served it (kept by the canary system, not published)

**Check**

1. Put a decoy key of your own in your own requests, from a free canary service or an empty AWS account of yours, and watch whether it is ever used. This checks the same path without trusting Phala.

**Limits**

- It samples: one request per model per hour. A leak that misses those requests is not seen.
- It catches whoever tries a key, not whoever only reads, and not someone who first checks which account a key belongs to and leaves ours alone.
- Someone who knows how the probe's requests look could skip them.
- Models that take no text (images, speech) are not covered; canary.json lists them.

## `canary/uses-published`

Every use of a decoy key sent to Phala's machines appears in canary.json within about two hours, with the model, the day the key was sent, its first use and the number of calls; the alarm is proven daily by a self-test that uses a key of its own.

**Level:** `declared`. Not checkable from outside today. Phala's statement.

**Evidence**

- canary.json: `uses`, `days` and `selftest_seen_at`

**Check**

1. It cannot be checked from outside: the record is Phala's. A self-test older than a day, or days marked as missing, says the record may be incomplete.

**Limits**

- A key's use is recorded by AWS when it is made; a call that AWS does not record is not seen.
- What the summary leaves out (the keys, the accounts that hold them, the source of each call) stays with Phala, so that the decoys keep working.
