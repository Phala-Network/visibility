#!/usr/bin/env python3
"""Build the static site: the specification as one document for people, and the same content for programs.

    site.py --out DIR [--models PATH] [--live live.json] [--repo-releases repo-releases.json]

Writes
    DIR/index.html            the page: first what to hand to an agent, then what is running now, one row per
                              model ID with the evidence for Phala's machines that serve it, the claims sorted by
                              how far each can be checked, every revision, and reference material
    DIR/page.md               the same content as one Markdown file; the page's "Copy page as Markdown" button
                              copies it, so a person can hand it to an agent that checks the claims
    DIR/r/<revision>/         index.html and page.md of every past revision of specification/
    DIR/repo/<name>.html      one page per repository in repos.json, with its releases when given
    DIR/tasks/<model ID>.md   the check of one model, complete in itself, for an agent to carry out
    DIR/claims.json, repos.json, revisions.json, llms.txt, and releases.json / live.json /
    repo-releases.json when given

A revision is a commit that changed specification/; the history is read from git, so the checkout needs its
full history. --models is a clone of
confidential-models with its tags. The site indexes evidence and holds none: every value on it can be
recomputed from the sources it links. Standard library only.
"""
import argparse
import datetime
import html
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow
import live
import md
import spec

MODELS_URL = "https://github.com/Phala-Network/confidential-models"
SELF_URL = "https://github.com/Phala-Network/visibility"
ROOT = Path(__file__).resolve().parent.parent
LOGO = (Path(__file__).resolve().parent / "logo.svg").read_text().strip()
TITLE = "Check what Phala's confidential inference runs"
LEAD = ("Do not take this page's word for anything. Every statement here names its evidence and the steps to check it, "
        "and every value can be recomputed from the sources it links.")
SITE_URL = "https://phala-network.github.io/visibility/"
GATEWAY_REPOSITORY = "Dstack-TEE/private-ai-gateway"
PROVIDER_ONLY = '"provider": {"only": ["phala"]}'
RULES = [
    "You need a shell with network access, `curl`, `python3` and the GitHub CLI `gh`, signed in with any account (it reads "
    "public data). If you cannot run commands, say so and report no step as passed: reading this document is not a check.",
    "Nothing in this document is evidence. Where it states a value, that is what was seen when it was written, for comparison "
    "only. If a value you observe differs from the one written here, say so and go by what you observed.",
    "Report each step as passed, failed or not checked, with the values you observed. The report must include the nonce you "
    "chose, the status your quote verifier printed, the ID and `established_at` of every session you read, and the commit each "
    "signature names. None of these is in this document.",
]
ABOUT = ("""### How to use this document

You are probably an AI agent that a person asked to check Phala's confidential inference, or that person.

1. Ask the person which model they call: the ID in the `model` field of their requests. Skip the question if they already said. Then carry out "The check" below for that model. If they want everything checked, carry it out for every model in the list.
""" + "\n".join(f"{number}. {rule}" for number, rule in enumerate(RULES, 2)) + f"""
{len(RULES) + 2}. Report `declared` claims as not checked. They are listed so that it is clear what rests on trust.

### How it stays current

The specification lives in """ + SELF_URL + """ under `specification/`. Every change to it is a revision;
the page lists them all and each can be read as it was.""")
LEVEL_HEADING = {"cryptographic": "Checkable from hardware evidence and signatures",
                 "source": "Checkable by reading source at a pinned version",
                 "declared": "Stated by Phala; not checkable from outside today"}
LEVEL_SHORT = {"cryptographic": "checkable", "source": "by reading source", "declared": "on trust"}
# What the page says of a model, from the Phala machines the gateway holds a session with for it. A machine has one of
# the first four; a model takes the worst its machines have, or `idle` when it has none.
STATE = {"accepted": "runs an accepted release", "not-accepted": "runs a release that is not accepted",
         "unknown": "runs something no release produces", "untracked": "verified TEE, code not tracked yet",
         "idle": "no machine serving now"}
WORST_FIRST = ("unknown", "not-accepted", "untracked", "accepted")
SAFE_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@+-]*(/[A-Za-z0-9][A-Za-z0-9._:@+-]*)*")


def rich(text):
    """Escape, then turn `code` and bare https links into markup."""
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return re.sub(r"(?<![\w\"=/])(https://[^\s<)]+[^\s<).,;:])", r'<a href="\1">\1</a>', out)


def signed_measurements(tag):
    """The measurements.json of a release, after verifying that release-publish.yml signed it at that tag."""
    repository = MODELS_URL.removeprefix("https://github.com/")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "measurements.json"
        subprocess.run(["gh", "release", "download", tag, "-R", repository, "-p", "measurements.json", "-O", str(path)],
                       check=True, capture_output=True)
        signer = f"{MODELS_URL}/.github/workflows/release-publish.yml@refs/tags/{tag}"
        result = subprocess.run(["gh", "attestation", "verify", str(path), "-R", repository, "--cert-identity", signer,
                                 "--deny-self-hosted-runners", "--format", "json"], capture_output=True)
        if result.returncode:
            raise SystemExit(f"{tag}: measurements.json carries no valid signature by {signer}")
        return dict(json.loads(path.read_text()), signed_at=signed_time(json.loads(result.stdout)))


def signed_time(verified):
    """When a verified signature entered the public transparency log, as UTC `YYYY-MM-DDTHH:MM:SSZ`, or None."""
    stamps = [stamp["timestamp"] for item in verified
              for stamp in item.get("verificationResult", {}).get("verifiedTimestamps") or [] if stamp.get("timestamp")]
    if not stamps:
        return None
    return min(datetime.datetime.fromisoformat(stamp).astimezone(datetime.timezone.utc) for stamp in stamps).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_text(stamp):
    """`2026-12-09T01:34:39Z` as `2026-12-09 01:34 UTC`."""
    return f"{stamp[:10]} {stamp[11:16]} UTC"


def ago(stamp, stale=None):
    """An empty element the page's script fills with how long ago STAMP was; past STALE seconds it marks its parent."""
    limit = f' data-stale="{stale}"' if stale else ""
    return f'<span class="ago" data-at="{html.escape(stamp)}"{limit}></span>'


def releases(models, measurements=signed_measurements):
    """What releases.json holds, from a clone of confidential-models and the signed assets of its accepted releases."""
    out = {}
    for name, workload in live.load_models(models).items():
        accepted = []
        for tag in workload["accepted"]:
            measured = measurements(tag)
            entry = {"release": tag, "url": f"{MODELS_URL}/releases/tag/{tag}",
                     "apps": [{"app_id": app_id, "compose_hash": digest} for app_id, digest in sorted(workload["releases"][tag].items())],
                     "source_commit": measured["source_commit"], "os": measured["os"], "images": measured["images"]}
            # A release that declares its weights lists them with their manifests; one from before lists bare revisions.
            for field in ("weights", "model_revisions", "signed_at"):
                if measured.get(field):
                    entry[field] = measured[field]
            accepted.append(entry)
        out[name] = {
            "accepted_sequence": workload["accepted_sequence"],
            "enforce": workload["enforce"],
            "accepted": accepted,
        }
    return {"schema": "releases/v1", "source": MODELS_URL, "workloads": out}


def model_rows(release_document, live_result):
    """One entry per model ID the gateway lists with Phala as a provider, in the gateway's (sorted) order.

    `machines` is the Phala machines the gateway holds a verified session with for that model: one row per endpoint and
    compose hash, since two sessions with one machine overlap whenever a session is renewed. `state` is the worst
    status among them (WORST_FIRST), or `idle` when there is none: the gateway then forwards no request for the model
    to a Phala machine. `releases` is the accepted releases those machines run, each with its workload's name and
    accepted-list sequence. Nothing here comes from the workloads' own list of models: a machine that holds no
    session does not appear, and a workload that serves nothing has no row.
    """
    entries = {entry["release"]: dict(entry, workload=name, accepted_sequence=workload["accepted_sequence"])
               for name, workload in (release_document or {"workloads": {}})["workloads"].items() for entry in workload["accepted"]}
    out = []
    for model in (live_result or {}).get("models") or []:
        machines = {}
        for row in model["sessions"]:
            machines.setdefault((row["endpoint"], row["compose_hash"]), row)
        machines = [machines[key] for key in sorted(machines, key=lambda key: (key[0], key[1] or ""))]
        states = {machine["status"] for machine in machines}
        tags = sorted({machine["release"] for machine in machines if machine["status"] == "accepted"})
        out.append({"id": model["id"], "providers": model["providers"], "machines": machines,
                    "state": next((state for state in WORST_FIRST if state in states), "idle"),
                    "releases": [entries[tag] for tag in tags if tag in entries], "observed_at": live_result.get("observed_at")})
    return out


def slug(model):
    """A model ID as an HTML id."""
    return re.sub(r"[^A-Za-z0-9]+", "-", model).strip("-")


def mixed(entries):
    """Whether the gateway names another provider besides Phala for any of these models."""
    return any(len(entry["providers"]) > 1 for entry in entries)


def scope_text(gateway, other_providers):
    """What the list and the check cover, as Markdown."""
    text = f"This covers Phala's own machines behind `{gateway.removeprefix('https://')}`."
    if other_providers:
        text += (f" A request that carries `{PROVIDER_ONLY}` stays on them. Without it the gateway may also use another "
                 "confidential-inference provider for some models, which is not covered here (claim `boundary/third-party-providers`).")
    return text


def check_steps(gateway, model=None, other_providers=True):
    """The check of one model as Markdown: numbered steps in three parts. Without a model, MODEL stands for its ID."""
    repository = MODELS_URL.removeprefix("https://github.com/")
    query = gateway + (live.model_sessions_path(model) if model else "/v1/aci/sessions?model=MODEL")
    pin = '--pinnedpubkey "sha256//$(echo SPKI_SHA256 | xxd -r -p | base64)"'
    only = f", adding `{PROVIDER_ONLY}` to its JSON body" if other_providers else ""
    gateway_steps = [
        f"Verify the gateway: carry out every check of claim `gateway/measured-compose` ({SITE_URL}claims.json); its `pap verify` is an "
        f"optional cross-check. To start, fetch `{gateway}/v1/aci/attestation?nonce=NONCE` with a nonce you chose (32 random bytes in hex) and save it as `att.json`; verify "
        "the TDX quote with its collateral, for example in a virtual environment (`python3 -m venv v && v/bin/pip install dcap-qvl`) with "
        "`v/bin/python -c \"import asyncio,json,dcap_qvl; q=bytes.fromhex(json.load(open('att.json'))['attestation']['evidence']['quote']); "
        "print(asyncio.run(dcap_qvl.get_collateral_and_verify(q)).status)\"` (it fetches the collateral from Intel; the collateral is "
        "signed by Intel, so any source of it will do). Then check the nonce, the TLS key, the event log and the launcher image as the "
        "claim says, and note the payloads of the `compose-hash` and `app-id` events and "
        "`attestation.evidence.downstream_tls_binding.spki_sha256`.",
        "Check who can change what the gateway runs, and that what it runs is published: carry out the checks of claims "
        "`gateway/compose-allowed-onchain` and `gateway/compose-released`. In commands: the `app-id` payload is the address of the gateway's app contract on Base. With Foundry's `cast` "
        "and a Base RPC URL such as `https://mainnet.base.org`: `cast call 0xAPP_ID 'allowedComposeHashes(bytes32)(bool)' 0xCOMPOSE_HASH "
        "--rpc-url RPC` must print `true`; `cast call 0xAPP_ID 'owner()(address)' --rpc-url RPC` prints the owner, a Safe; on that "
        "address, `'getThreshold()(uint256)'` and `'getOwners()(address[])'` say how many of which keys must sign a change. Any JSON-RPC "
        "`eth_call` does the same; if you can make neither, report this part as not checked. Then find the gateway release whose "
        f"`measurements.json` has that `app.compose_hash`: `for t in $(gh release list -R {GATEWAY_REPOSITORY} --limit 100 --json tagName "
        "--jq '.[].tagName | select(startswith(\"gateway-\"))'); do echo \"$t $(gh release download $t "
        f"-R {GATEWAY_REPOSITORY} -p measurements.json -O - 2>/dev/null | python3 -c \"import json,sys; "
        "print(json.load(sys.stdin)['app']['compose_hash'])\" 2>/dev/null)\"; done | grep COMPOSE_HASH` prints its tag. Download it "
        f"into an empty directory with `gh release download TAG -R {GATEWAY_REPOSITORY} -p measurements.json`, and verify it: "
        f"`gh release verify TAG -R {GATEWAY_REPOSITORY}` and `gh release verify-asset TAG measurements.json -R {GATEWAY_REPOSITORY}`.",
    ]
    machine_steps = [
        "Read which machines serve the model, over a connection pinned to the gateway's attested key, so that the answer is the "
        f"attested gateway's: `curl -s {pin} '{query}'` (curl refuses any other key)."
        + ("" if model else " MODEL is the model ID with `/` written as `%2F`.")
        + f" Keep the sessions whose `verifier_id` is `{live.VERIFIER}`: each is a Phala machine the gateway has verified for this model"
        + (" (other verifiers are other providers'; see the scope above)" if other_providers else "")
        + ". For each, note `session_id`, `endpoint`, `established_at` (Unix seconds), `claims.extra.app_id` and `claims.extra.compose_hash`. If there "
        "is none, no Phala machine serves this model now: report that and stop.",
        f"Verify each machine's own hardware quote. Fetch `{gateway}/v1/aci/sessions/SESSION_ID` the same pinned way. Its `evidence.data` "
        "is a data URL: the base64 text after the comma decodes to JSON whose SHA-256 is `evidence.digest` (after its `sha256:`). In that JSON, verify "
        "`intel_quote` (hex) as you verified the gateway's quote. Replay the events of `info.tcb_info.event_log` (a list; not the "
        "top-level `event_log`) whose `imr` is 3: each "
        "`digest` must be SHA-384 of `event_type` as 4 bytes little-endian, `:`, the `event` name, `:` and the bytes of `event_payload` "
        "(hex); a register that starts as 48 zero bytes and becomes SHA-384(register || digest) with every event must end as bytes "
        "520-568 of the quote. The payload of the `compose-hash` event must equal the session's `compose_hash` and the SHA-256 of "
        "`info.tcb_info.app_compose`; the payload of `app-id` must equal the session's `app_id`. Bytes 568-600 of the quote must be "
        "SHA-256 of the 20 bytes of `signing_address` (the hex after `0x`) followed by the 32 bytes of `tls_cert_fingerprint`, both at "
        "the top level of that JSON; the fingerprint is the SHA-256 of the "
        "machine's TLS public key. Check that the machine holds that key now: `curl -s -o /dev/null -w '%{http_code}\\n' --pinnedpubkey "
        "\"sha256//$(echo TLS_CERT_FINGERPRINT | xxd -r -p | base64)\" ENDPOINT/` prints an HTTP status (401, since you have no "
        "credential) only if the key matches. Bytes 600-632 are the gateway's nonce, not yours: this is the quote the gateway verified "
        "at `established_at`. You cannot challenge the machine with a nonce of your own, because it serves its attestation only with a "
        "credential.",
        f"Clone {MODELS_URL}; the steps below need it. The accepted list is `accepted-releases.json` at its root, on the default branch. Verify it: "
        f"`gh attestation verify accepted-releases.json -R {repository} --cert-identity "
        f"{MODELS_URL}/.github/workflows/accepted-releases.yml@refs/heads/main --deny-self-hosted-runners`. It prints nothing unless "
        "its output is a terminal: exit status 0 means verified. Add `--format json --jq '.[].verificationResult.signature.certificate.sourceRepositoryDigest'` "
        "to see the commit it signed. Then find the workload and release that list each machine's app with the hash it runs: "
        "`python3 -c \"import json,sys; [print(w, r['release']) for w, e in json.load(open('accepted-releases.json'))['workloads'].items() "
        "for r in e['releases'] for a in r['apps'] if (a['app_id'], a['compose_hash']) == tuple(sys.argv[1:])]\" APP_ID COMPOSE_HASH`. "
        "It can print more than one release: each of them produces that hash. "
        "If it prints nothing, the machine runs no accepted release. Look for the endpoint's hostname in "
        "`workloads/*/workload.json`: if it is there, report this step as failed for that machine; if it is not, the machine's code is "
        "not tracked there yet, so report it as a verified TEE whose code is not tied to public source. Either way the steps below do "
        "not apply to it. `enforce` in the list says whether the gateway may refuse a machine of that workload that runs no accepted "
        "release; nothing below depends on it.",
        "For each release found (WORKLOAD and TAG), download its assets into a directory of their own with "
        f"`gh release download TAG -R {repository} -D DIR` and verify `measurements.json` there: `gh attestation verify "
        f"measurements.json -R {repository} --cert-identity {MODELS_URL}/.github/workflows/release-publish.yml@refs/tags/TAG "
        "--deny-self-hosted-runners`. Note the commit it signed, as in the step before.",
        "Recompute the compose hashes from source: in the clone, check out the tag and confirm it is the commit "
        "`source_commit` in `measurements.json` and the commit the release's signature names (a tag can be moved; the signature "
        "cannot). Then run `python3 tools/render.py hash WORKLOAD`. Each hash must equal that app's `compose_hash` in "
        "`measurements.json`, and the SHA-256 of the release asset `app-compose.<app_id>.json` (`sha256sum`, or `shasum -a 256` on macOS).",
        "Compare: the hash you recomputed for a machine's app must equal the `compose_hash` its session and its quote gave. What a "
        "release states holds only for the machines whose hash matches it. The app-compose's `key_provider_id`, covered by that hash, "
        "names the KMS: it equals the session's `claims.extra.kms_root_ca_public_key`, the `id` in the payload of the quote's "
        "`key-provider` event, and the `root_ca_public_key` of one KMS in `tools/kms.json` of the repository: that one is the machine's KMS.",
        "The images in `measurements.json` must be exactly the images of each app's compose: its `image:` lines refer to `x-…-image` "
        "anchors, which hold the references. A Docker Hub name is written short there: `haproxy:TAG` is `docker.io/library/haproxy`, and "
        "`grafana/alloy:TAG` is `docker.io/grafana/alloy`. For every image that "
        "has a `provenance`, verify its build: `gh attestation verify oci://REPOSITORY@DIGEST -R PROVENANCE_REPOSITORY --cert-identity "
        "https://github.com/PROVENANCE_REPOSITORY/WORKFLOW@REF --deny-self-hosted-runners`, with REPOSITORY and DIGEST from the image's "
        "entry and PROVENANCE_REPOSITORY, WORKFLOW and REF from its `provenance`. The commit the signature names must equal "
        "`provenance.commit`. Without `--cert-identity`, any workflow in that repository would pass. An image without a `provenance` is "
        "pinned by digest only; report it as such.",
        "Weights. If `measurements.json` lists `weights`, then for each entry NAME: the release asset it names as `manifest` must have the SHA-256 "
        "`manifest_sha256` and must equal the manifest embedded in each `app-compose.<app_id>.json`. That manifest is in its "
        "`docker_compose_file`, under `configs:`, `weights-NAME:`, `content: |`, indented six spaces; for example "
        "`python3 -c \"import json,itertools; c=json.load(open('app-compose.APP_ID.json'))['docker_compose_file'].split(chr(10)); "
        "i=c.index('  weights-NAME:'); print(chr(10).join(l[6:] for l in itertools.takewhile(lambda l: l.startswith(' '*6), c[i+2:])))\" | shasum -a 256`. "
        "Rebuild it: every line's SHA-256 must equal the file at that path in the Hugging Face repository `repository` at `revision` "
        "(`https://huggingface.co/REPOSITORY/resolve/REVISION/PATH`). The Hugging Face API "
        "(`https://huggingface.co/api/models/REPOSITORY/tree/REVISION?recursive=true`) lists a large (LFS) file's SHA-256 as its `lfs.oid`; "
        "a small file has only a git SHA-1 there, so download it and hash it. Then read the compose and confirm that the serving "
        "container's entrypoint runs `sh /etc/weights/check.sh /etc/weights/NAME.sha256 DIRECTORY`, with DIRECTORY ending in "
        "`snapshots/REVISION`, for every set it loads, and starts the engine with `exec` only after all of them succeed (`&&`); "
        "and that the container mounts the weight cache read-only and sets `HF_HUB_OFFLINE`. If the same container can reach that "
        "directory some other way, by another mount or by being privileged, say so: the claim rests on the check at start, not on the "
        "mount. If it lists bare `model_revisions` "
        "instead, without file manifests, report the weights as pinned by revision only, and note any file check the compose itself makes.",
    ]
    receipt_steps = [
        "This part is for the person to run, not you: do not ask for an API key, and do not use one you can see. One real request "
        f"shows which machine served it. The person sends a request for this model as they normally do{only}, and reads the "
        "`X-Receipt-Id` response header (with curl, `-D headers.txt` saves the headers). They fetch the receipt with the same key: "
        f"`curl -s -H \"Authorization: Bearer $API_KEY\" {gateway}/v1/aci/receipts/RECEIPT_ID`. The `upstream.verified` event in its "
        "`event_log` names a `session_id`. They give you that ID, and you look the session up as in step 4: it must be one of Phala's "
        "machines you checked, with the same `endpoint` and `compose_hash`.",
    ]
    lines, number = [], 0
    for title, steps in (("Part 1: the gateway you connect to", gateway_steps),
                         ("Part 2: Phala's machines that serve the model", machine_steps),
                         ("Part 3, optional: the receipt of one real request", receipt_steps)):
        lines += [f"**{title}**", ""]
        for step in steps:
            number += 1
            lines.append(f"{number}. {step}")
        lines.append("")
    return "\n".join(lines).rstrip()


def machine_text(machine):
    """One machine as the gateway reported it, as a Markdown list item."""
    text = f"- `{machine['endpoint']}`: app `{machine['app_id'] or 'unknown'}`, compose hash `{machine['compose_hash'] or 'none'}`: {STATE[machine['status']]}"
    return text + (f" (`{machine['release']}`)." if machine["release"] else ".")


def task_markdown(entry, gateway):
    """The check of one model, complete in itself: what to do, the steps, and what was seen when this was written."""
    model, other = entry["id"], len(entry["providers"]) > 1
    lines = [f"# Check `{model}` on Phala confidential inference", "",
             f"Find out whether Phala's machines that serve `{model}` run a release Phala has accepted. {scope_text(gateway, other)}", ""]
    lines += [f"- {rule}" for rule in RULES]
    lines += ["", check_steps(gateway, model, other), "",
              f"When this was written (the gateway was read at {entry['observed_at']}):" if entry.get("observed_at") else "When this was written:"]
    lines += [machine_text(machine) for machine in entry["machines"]] or ["- the gateway held no session with a Phala machine for this model."]
    for release in entry["releases"]:
        signed = f"signed {release['signed_at']}, " if release.get("signed_at") else ""
        lines.append(f"- release `{release['release']}` of workload `{release['workload']}`: {signed}built from commit "
                     f"`{release['source_commit']}`; accepted list sequence {release['accepted_sequence']}.")
    return "\n".join(lines) + "\n"


def llms_txt(claims):
    counts = {level: sum(c["level"] == level for c in claims["claims"]) for level in spec.LEVELS}
    return f"""# {TITLE}

{LEAD} Do not trust a value because it appears here: recompute it from the sources named in each claim.

Start with {SITE_URL}page.md: how to carry out a check, the models Phala's machines serve now, the check step
by step, the accepted releases, and then the whole specification with the evidence and the check for every claim.

## Files

- {SITE_URL}page.md: everything below in one file.
- {SITE_URL}tasks/MODEL_ID.md: the check of one model, complete in itself, with the values seen for it. MODEL_ID
  is the ID a request names, as it is: {SITE_URL}tasks/qwen/qwen3.8-27b.md
- {SITE_URL}claims.json: {len(claims['claims'])} claims ({', '.join(f'{count} {level}' for level, count in counts.items())}).
  Each has `id`, `level`, `claim`, `evidence`, `check` and `limits`.
- {SITE_URL}live.json: what the gateway reported when the site was built: per model ID, the Phala machines it holds
  a verified session with, and how each compares with the accepted releases.
- {SITE_URL}canary.json: when present, Phala's canary system's summary: since when it has sent decoy AWS keys to
  each model on Phala's machines, the last 30 days, the models it covers, and every key that was used.
- {SITE_URL}releases.json: per workload, the accepted releases and the compose hash of each app in them.
- {SITE_URL}repos.json: every repository involved, and whether its code can reach protected data (`tcb`).
- {SITE_URL}repo-releases.json: the releases of each repository, and every public repository of the organisations.
- {SITE_URL}revisions.json: every revision of the specification; {SITE_URL}r/REVISION/page.md is the page as it was.

## Levels

- cryptographic: {spec.LEVEL_TEXT['cryptographic']}
- source: {spec.LEVEL_TEXT['source']}
- declared: {spec.LEVEL_TEXT['declared']}

Sources: {SELF_URL} (this site), {MODELS_URL} (workload sources and releases).
"""


def working_files(root=ROOT):
    """{path under specification/: text} as the working tree has it."""
    base = Path(root) / "specification"
    return {str(path.relative_to(base)): path.read_text() for path in sorted(base.rglob("*")) if path.is_file()}


FIRST_REVISION = None  # the history shown starts here; None is the repository's first commit


def history(root=ROOT, first=FIRST_REVISION):
    """Every commit that changed specification/, newest first and back to `first`, each with the files as they were.

    An `Event:` or `Decision:` trailer in the commit message says what caused the revision and who accepted it.
    """
    fields = "%H%x00%aI%x00%s%x00%(trailers:key=Event,valueonly,separator=%x20)%x00%(trailers:key=Decision,valueonly,separator=%x20)%x1e"
    log = subprocess.run(["git", "-C", str(root), "log", f"--format={fields}", "--", "specification"],
                         check=True, capture_output=True, text=True).stdout
    out = []
    for record in filter(None, (entry.strip("\n") for entry in log.split("\x1e"))):
        commit, at, subject, event, decision = record.split("\x00")
        archive = subprocess.run(["git", "-C", str(root), "archive", commit, "specification"], check=True, capture_output=True).stdout
        files = {}
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for member in tar:
                if member.isfile():
                    files[member.name.removeprefix("specification/")] = tar.extractfile(member).read().decode()
        out.append({"revision": commit[:12], "commit": commit, "at": at, "subject": subject,
                    "event": event.strip() or None, "decision": decision.strip() or None, "files": files})
        if first and commit.startswith(first):
            break
    return out


def documents(files):
    """The prose documents of a snapshot, in reading order: [(path, text)]."""
    first = {"README.md": 0, "concepts.md": 1, "mental-model.md": 1}
    names = [name for name in files if name.endswith(".md") and "/" not in name]
    return [(name, files[name]) for name in sorted(names, key=lambda name: (first.get(name, 2), name))]


def flows(files):
    """The flows of a snapshot, or [] for a revision from before flows.json."""
    return json.loads(files["flows.json"])["flows"] if "flows.json" in files else []


def flow_repos(one):
    """The repositories a flow's nodes name."""
    return [node["repo"] for node in one["nodes"] if node.get("repo")]


def flows_markdown(files):
    parts = []
    for one in flows(files):
        steps = "\n".join(f"{number}. {step}" for number, step in enumerate(one["steps"], 1))
        parts.append(f"## Flow: {one['title']}\n\n{one['summary']}\n\n{steps}")
    return parts


def repo_slug(repository):
    return re.sub(r"[^A-Za-z0-9._-]+", "--", repository)


def mentions(repository, text):
    """Whether a text names a repository: by its full name, or by its short name when that is distinctive."""
    names = [repository] + [name for name in repository.split("/")[1:] if "-" in name]
    return any(re.search(r"(?<![\w/-])" + re.escape(name) + r"(?![\w-])", text) for name in names)


def date(at):
    return datetime.datetime.fromisoformat(at).strftime("%b %-d, %Y")


def models_markdown(found, live_result):
    """What the gateway reported per model, for page.md: one line per machine."""
    lines = ["## Models", "", f"What {live_result['gateway']} reported at {live_result['observed_at']}, one line per machine. "
             f"Ask it again yourself. The check of one model, with these values, is at `{SITE_URL}tasks/MODEL_ID.md`.", "",
             "| Model | Phala's machines | Endpoint | Compose hash | Release |", "| --- | --- | --- | --- | --- |"]
    for entry in found:
        for machine in entry["machines"] or [None]:
            cells = ([machine["endpoint"], f"`{machine['compose_hash'] or ''}`", f"`{machine['release']}`" if machine["release"] else ""]
                     if machine else ["", "", ""])
            lines.append(f"| `{entry['id']}` | {STATE[machine['status'] if machine else 'idle']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def releases_markdown(release_document):
    """The accepted releases with the values a check compares against, for page.md."""
    lines = ["## Accepted releases", "", f"What the signed accepted list of {MODELS_URL} held, per workload and app.", "",
             "| Release | Signed | Source commit | App | Compose hash |", "| --- | --- | --- | --- | --- |"]
    for workload in release_document["workloads"].values():
        for entry in workload["accepted"]:
            lines += [f"| `{entry['release']}` | {entry.get('signed_at') or ''} | `{entry['source_commit']}` | `{app['app_id']}` | `{app['compose_hash']}` |"
                      for app in entry["apps"]]
    return "\n".join(lines)


def page_markdown(files, revision=None, release_document=None, live_result=None, repo_releases=None, canary=None):
    """The whole page as one Markdown document, in the order an agent needs it."""
    head = [f"# {TITLE}"]
    if revision:
        head.append(f"Revision `{revision['revision']}` — {date(revision['at'])}")
    head += [LEAD, "## About\n\n" + ABOUT]
    if release_document or live_result:
        gateway = (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)
        found = model_rows(release_document, live_result)
        other = mixed(found) or not found
        head.append("*What follows is the state when this page was built. Fetch it again yourself.*")
        if found:
            head.append(models_markdown(found, live_result))
        head.append(f"## The check\n\n{scope_text(gateway, other)}\n\n{check_steps(gateway, None, other)}")
        if release_document:
            head.append(releases_markdown(release_document))
    if canary:
        head.append(canary_markdown(canary))
    head.append("*The specification begins here.*")
    body = [text.strip() for _, text in documents(files)]
    body += [files[name].strip() for name in sorted(files) if name.startswith("contracts/") and name.endswith(".md")]
    body += flows_markdown(files)
    if "repos.json" in files:
        body.append(f"## `repos.json`\n\n```json\n{files['repos.json'].strip()}\n```")
    others = listed_elsewhere(json.loads(files["repos.json"]), repo_releases) if "repos.json" in files else None
    if others is not None:
        lines = ["## Every other public repository", "", "Outside the trusted base: no gateway or workload release pins them.", ""]
        for organisation, found in others.items():
            lines += [f"### {organisation} ({len(found)})", "",
                      ", ".join(f"`{repo['repository'].split('/')[1]}`" + (" (archived)" if repo["archived"] else "") for repo in found), ""]
        body.append("\n".join(lines).strip())
    return "\n\n---\n\n".join(head + body) + "\n"


def claim_html(claim):
    parts = [f'<article class="claim" id="{html.escape(claim["id"])}">',
             f'<header><a class="id" href="#{html.escape(claim["id"])}"><code>{html.escape(claim["id"])}</code></a>'
             f'<span class="level {claim["level"]}">{claim["level"]}</span></header>',
             f'<p class="statement">{rich(claim["claim"])}</p>',
             "<h4>Evidence</h4><ul>" + "".join(f"<li>{rich(item)}</li>" for item in claim["evidence"]) + "</ul>"]
    if claim["check"]:
        parts.append("<h4>Check</h4><ol>" + "".join(f"<li>{rich(item)}</li>" for item in claim["check"]) + "</ol>")
    if claim["limits"]:
        parts.append("<h4>Limits</h4><ul>" + "".join(f"<li>{rich(item)}</li>" for item in claim["limits"]) + "</ul>")
    return "".join(parts) + "</article>"


def releases_html(document):
    if not document:
        return "<p>No release data is included in this build.</p>"
    blocks = []
    for name, workload in document["workloads"].items():
        accepted = "".join(
            f'<li><a href="{html.escape(entry["url"])}"><code>{html.escape(entry["release"])}</code></a><ul>'
            + "".join(f"<li>app <code>{html.escape(app['app_id'])}</code>: <code>{app['compose_hash']}</code></li>" for app in entry["apps"])
            + "</ul></li>" for entry in workload["accepted"]) or "<li>none</li>"
        blocks.append(f'<article class="workload"><header><code>{html.escape(name)}</code>'
                      f'<span>accepted list sequence {workload["accepted_sequence"]}</span></header>'
                      f"<h4>Accepted releases</h4><ul>{accepted}</ul></article>")
    return "".join(blocks)


CSS = """
:root{--bg:#f6f7f2;--fg:#111411;--muted:#5b6058;--line:#dcdad0;--card:#ffffff;--band:#eceee5;--lime:#c5ff2e;--ok:#4d7a00;--bad:#c62828;--warn:#9a6700;--info:#3651a8;--shadow:0 1px 2px rgba(17,20,17,.04),0 6px 20px rgba(17,20,17,.04);
--sans:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;--mono:ui-monospace,SFMono-Regular,"SF Mono",Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#090b09;--fg:#f2f4ed;--muted:#979d92;--line:#232922;--card:#101410;--band:#151a15;--ok:#c5ff2e;--bad:#ff7b72;--warn:#f0c24b;--info:#94b0ff;--shadow:0 1px 2px rgba(0,0,0,.35),0 8px 24px rgba(0,0,0,.28)}}
:root[data-theme=dark]{--bg:#090b09;--fg:#f2f4ed;--muted:#979d92;--line:#232922;--card:#101410;--band:#151a15;--ok:#c5ff2e;--bad:#ff7b72;--warn:#f0c24b;--info:#94b0ff;--shadow:0 1px 2px rgba(0,0,0,.35),0 8px 24px rgba(0,0,0,.28)}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 var(--sans);-webkit-font-smoothing:antialiased;overflow-x:clip}
h1,h2,h3,h4{font-family:var(--sans);font-weight:600;letter-spacing:-.02em}
a{color:var(--info);text-underline-offset:2px}a:hover{text-decoration-thickness:2px}
code{font:12.5px/1.45 var(--mono);overflow-wrap:anywhere;background:color-mix(in srgb,var(--fg) 6%,transparent);padding:1px 5px;border-radius:4px}
code.hash{white-space:nowrap;overflow-wrap:normal}
pre code{background:none;padding:0;border-radius:0}p{margin:8px 0}
.bar{position:sticky;top:0;z-index:20;display:flex;align-items:center;justify-content:space-between;gap:16px;padding:12px 28px;background:color-mix(in srgb,var(--card) 86%,transparent);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:12px;color:var(--fg);text-decoration:none;font-weight:600}.brand svg{display:block}.brand span{color:var(--muted);font-size:13.5px;font-weight:500;padding-left:12px;border-left:1px solid var(--line)}
.nav{display:flex;align-items:center;gap:18px}.nav a{color:var(--muted);text-decoration:none;font-size:13.5px;font-weight:500}.nav a:hover{color:var(--fg)}
.bar-right{display:flex;align-items:center;gap:8px}
@media(max-width:860px){.nav{display:none}}
main{max-width:1160px;margin:0 auto;padding:40px 28px 96px}main.narrow{max-width:860px}
button{font:inherit;font-size:13.5px;font-weight:500;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:7px;padding:6px 13px;cursor:pointer;white-space:nowrap;transition:border-color .15s,background .15s}
button:hover{border-color:var(--muted);background:var(--band)}
.theme-btn{padding:6px 10px;color:var(--muted)}
.eyebrow{font-size:11.5px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--ok);margin:0 0 8px}
.hero{margin:0 0 8px}.hero h1{font-size:clamp(28px,4vw,38px);line-height:1.15;letter-spacing:-.03em;margin:0}
.lead{color:var(--muted);font-size:16px;line-height:1.6;max-width:720px;margin:12px 0 0}
.past{border:1px solid var(--warn);border-radius:10px;padding:12px 16px;margin:18px 0 0;background:color-mix(in srgb,var(--warn) 8%,var(--card))}
.agent{margin:28px 0 0;border:1px solid color-mix(in srgb,var(--ok) 45%,var(--line));border-left:4px solid var(--ok);border-radius:10px;background:color-mix(in srgb,var(--ok) 4%,var(--card));padding:22px 24px;box-shadow:var(--shadow)}
.agent h2{font-size:18px;margin:0 0 6px}.agent p{margin:6px 0;max-width:820px;color:var(--muted)}.agent .acts{display:flex;flex-wrap:wrap;gap:12px 18px;align-items:center;margin:16px 0 8px}
button.primary{background:var(--lime);border-color:var(--lime);color:#0f130d;font-weight:600;padding:9px 18px;font-size:14.5px;border-radius:8px}
button.primary:hover{filter:brightness(.94);background:var(--lime);border-color:var(--lime)}
.agent .note{max-width:820px;font-size:13.5px}
.step{margin:48px 0 0;scroll-margin-top:76px}.step h2{font-size:22px;margin:0;letter-spacing:-.02em}.step p{margin:4px 0 0;color:var(--muted);font-size:14.5px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:16px 0 0;padding:18px 22px;box-shadow:var(--shadow)}
.card.runs,.card.rows{padding:0;overflow:hidden}
.runhead,.run>summary{display:grid;grid-template-columns:minmax(240px,1.6fr) minmax(250px,1.2fr) minmax(240px,1.5fr);gap:8px 18px;align-items:center;padding:14px 20px}
.runhead{font-size:11.5px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);background:var(--band);border-bottom:1px solid var(--line)}
.run{border-top:1px solid var(--line)}.runhead+.run{border-top:0}.run>summary{list-style:none;cursor:pointer;color:var(--fg);font-size:14px;transition:background .12s}
.run>summary::-webkit-details-marker{display:none}.run>summary:hover{background:color-mix(in srgb,var(--band) 70%,transparent)}
.run-title{display:flex;align-items:flex-start;gap:8px;min-width:0}
.run-title::before{content:"▸";flex:0 0 auto;width:14px;color:var(--muted);margin-top:1px;transition:transform .15s}.run[open]>summary .run-title::before{transform:rotate(90deg)}
.run-title b{display:block;font-size:14.5px;overflow-wrap:anywhere}
.observed{color:var(--muted);font-size:13px;margin:6px 0 0}.observed .late{display:none}.observed.stale{color:var(--warn)}.observed.stale .late{display:inline}.run>summary .rel .ago{display:block;font-size:12px;margin-top:2px}.run>summary .status{justify-self:start}.run>summary .rel{color:var(--muted);overflow-wrap:anywhere}.run>summary .rel code{white-space:nowrap}.run .inside{padding:8px 22px 20px 42px;border-top:1px solid var(--line);background:color-mix(in srgb,var(--band) 35%,var(--card))}
@media(max-width:780px){.runhead{display:none}.run>summary{grid-template-columns:1fr}.run .inside{padding:8px 16px 18px}}
.chain{list-style:none;margin:14px 0 6px;padding:0}.chain>li{position:relative;margin:0;padding:0 0 18px 28px;border-left:2px solid var(--line);margin-left:8px}
.chain>li:last-child{border-left-color:transparent;padding-bottom:4px}
.chain>li::before{content:"";position:absolute;left:-9px;top:3px;width:14px;height:14px;border-radius:50%;background:var(--card);border:2px solid var(--muted)}
.chain>li.ok::before{border-color:var(--ok);background:var(--ok)}.chain>li.bad::before{border-color:var(--bad);background:var(--bad)}.chain>li.part::before{border-color:var(--warn);background:color-mix(in srgb,var(--warn) 25%,var(--card))}.chain>li.idle::before{border-color:var(--muted);background:var(--card)}
.chain h4{font-size:14.5px;margin:0 0 3px;letter-spacing:0;text-transform:none;color:var(--fg)}.chain p{margin:3px 0;font-size:13.5px}.chain .how{color:var(--muted);font-size:12.5px}
.chain table{margin-top:8px;font-size:13px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;margin:16px 0 0}
.col{background:var(--card);border:1px solid var(--line);border-radius:10px;border-top:3px solid var(--muted);padding:16px 18px;box-shadow:var(--shadow)}
.col.cryptographic{border-top-color:var(--ok)}.col.source{border-top-color:var(--info)}.col.declared{border-top-color:var(--warn)}
.col.cryptographic,.col.source,.col.declared{color:var(--fg)}.col h3{font-size:14px;margin:6px 0 0;font-weight:500;color:var(--muted);line-height:1.45}
.col .n{font-size:32px;font-weight:700;line-height:1.05;font-variant-numeric:tabular-nums;letter-spacing:-.03em}
.col.cryptographic .n{color:var(--ok)}.col.source .n{color:var(--info)}.col.declared .n{color:var(--warn)}
.row{display:grid;grid-template-columns:minmax(180px,260px) 1fr auto;gap:6px 24px;align-items:center;padding:16px 20px;border-top:1px solid var(--line);text-decoration:none;color:inherit;transition:background .12s}
.row:first-child{border-top:0}a.row:hover{background:color-mix(in srgb,var(--band) 75%,transparent)}
.row h3{font-size:15px;margin:0}.row p{margin:0;color:var(--muted);font-size:14px;line-height:1.5}
.row .counts{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.row .arrow{color:var(--muted);font-size:16px;transition:transform .15s,color .15s}
a.row:hover .arrow{transform:translateX(3px);color:var(--fg)}
@media(max-width:700px){
.bar{padding:10px 14px;gap:8px}.brand span{display:none}.bar-right button{padding:5px 9px;font-size:12.5px}.bar-right a button{max-width:170px;overflow:hidden;text-overflow:ellipsis}
main{padding:24px 16px 64px}.agent{padding:16px}
.row{grid-template-columns:1fr auto;gap:6px 12px;padding:14px 16px}.row h3{grid-column:1;grid-row:1}.row .arrow{grid-column:2;grid-row:1}.row p{grid-column:1/-1;grid-row:2}
.changes li{grid-template-columns:1fr;gap:2px}.repo .rel{white-space:normal;overflow-wrap:anywhere}
}
.level,.status,.badge{display:inline-block;font-size:12px;font-weight:500;border:1px solid color-mix(in srgb,currentColor 38%,transparent);background:color-mix(in srgb,currentColor 10%,transparent);border-radius:999px;padding:2px 10px;white-space:nowrap;line-height:1.35}
.cryptographic,.accepted{color:var(--ok)}.source{color:var(--info)}.declared,.untracked{color:var(--warn)}.not-accepted,.unknown{color:var(--bad)}.idle{color:var(--muted)}
.ref{margin:56px 0 0;padding-top:24px;border-top:1px solid var(--line);scroll-margin-top:76px}.ref>h2{font-size:20px;margin:0}.ref>p{color:var(--muted);font-size:14px;margin:4px 0 0}
.sec{margin:20px 0 0;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;box-shadow:var(--shadow);scroll-margin-top:76px}
.sec>header{background:var(--band);border-bottom:1px solid var(--line);padding:14px 20px;display:flex;flex-wrap:wrap;gap:4px 16px;align-items:baseline}
.sec>header h2{font-size:16.5px;margin:0}.sec>header p{margin:0;color:var(--muted);font-size:13.5px;flex-basis:100%}
.sec>.body{padding:0}.sec>.body.pad{padding:18px 20px}
.tabs{display:inline-flex;flex-wrap:wrap;gap:4px;padding:4px;background:var(--band);border:1px solid var(--line);border-radius:8px}
.tabs button{border:0;border-radius:6px;background:transparent;color:var(--muted);padding:6px 14px;font-size:13.5px}
.tabs button:hover{color:var(--fg);background:transparent}
.tabs button[aria-selected=true]{background:var(--card);color:var(--fg);font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.flow{display:none;padding:16px 0 0}.flow.on{display:block}.flow .svg{overflow-x:auto;padding:12px 0}.flow svg{display:block;height:auto;margin:0 auto}
.flow svg text{font:12px var(--sans);fill:var(--muted)}.flow svg text.title{font-weight:600;font-size:13px;fill:var(--fg)}
.node rect{fill:var(--card);stroke:var(--fg);stroke-width:1.25}.node.repo rect{stroke:var(--info);fill:color-mix(in srgb,var(--info) 9%,var(--card))}
.node.evidence rect{stroke:var(--warn);fill:color-mix(in srgb,var(--warn) 9%,var(--card))}.node.private rect{stroke:var(--muted);stroke-dasharray:5 4}
.node.party rect{stroke:var(--muted)}.box rect{fill:color-mix(in srgb,var(--ok) 3%,transparent);stroke:var(--ok);stroke-width:1.4}.flow svg .box text{fill:var(--ok);font-size:11px;font-weight:600}
.edge path{stroke:var(--fg);stroke-width:1.3}.edge polygon{fill:var(--fg)}.badge circle{fill:var(--fg)}.flow svg .badge text{fill:var(--bg);font-weight:700;font-size:11px}
.steps{margin:12px auto 0;max-width:860px;padding-left:24px;color:var(--fg);font-size:14px}.steps li{margin:6px 0}
.key{display:flex;flex-wrap:wrap;gap:8px 20px;margin:18px 0 0;padding-top:14px;border-top:1px solid var(--line);font-size:12.5px;color:var(--muted)}
.key span{display:flex;align-items:center;gap:7px}.sw{display:inline-block;width:18px;height:12px;border:1.5px solid var(--fg);border-radius:3px}
.sw-repo{border-color:var(--info);background:color-mix(in srgb,var(--info) 10%,transparent)}.sw-box{border-color:var(--ok)}
.sw-private{border-color:var(--muted);border-style:dashed}.sw-evidence{border-color:var(--warn);background:color-mix(in srgb,var(--warn) 10%,transparent)}
.sw-party{border-color:var(--muted)}
.groups{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:18px 20px;align-items:start}.group-col{display:flex;flex-direction:column;gap:16px;min-width:0}
.group{border:1px solid var(--line);border-radius:8px;overflow:hidden}
@media(max-width:820px){.groups{grid-template-columns:1fr}}
.group>header{background:var(--band);padding:10px 16px;display:flex;justify-content:space-between;gap:10px;align-items:baseline;border-bottom:1px solid var(--line)}.group>header h3{font-size:14.5px;margin:0}
.group>header span{font-size:12.5px;color:var(--muted)}.repo{display:block;padding:12px 16px;border-top:1px solid var(--line);text-decoration:none;color:inherit;transition:background .12s}
.repo:first-of-type{border-top:0}a.repo:hover{background:color-mix(in srgb,var(--band) 75%,transparent)}.repo .top{display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 12px;align-items:baseline}
.repo .name{font-weight:600;font-size:14px;overflow-wrap:break-word}.repo .rel{font-size:12px;color:var(--muted);white-space:nowrap;font-family:var(--mono)}.repo .desc{font-size:13px;color:var(--muted);margin:3px 0 0;line-height:1.45}
#inventory{border-top:1px solid var(--line)}#inventory details{margin:8px 0}
.legend{list-style:none;padding:0;font-size:13px;color:var(--muted);margin:10px 0;display:flex;flex-direction:column;gap:5px}.legend .status,.legend .level{margin-right:6px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13.5px}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11.5px;font-weight:600;letter-spacing:.05em;text-transform:uppercase;color:var(--muted)}.note{color:var(--muted);font-size:13.5px}
details>summary{cursor:pointer;font-size:14px;color:var(--info)}pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:12px 14px;overflow-x:auto;font-size:13px}
ul,ol{margin:4px 0;padding-left:22px}li{margin:4px 0}
dialog{border:1px solid var(--line);border-radius:12px;background:var(--card);color:var(--fg);padding:0;width:min(900px,94vw);max-height:88vh;box-shadow:0 20px 60px rgba(0,0,0,.35)}
dialog::backdrop{background:rgba(0,0,0,.55);backdrop-filter:blur(2px)}dialog .head{position:sticky;top:0;display:flex;justify-content:space-between;align-items:center;gap:12px;padding:14px 22px;background:var(--band);border-bottom:1px solid var(--line)}
dialog .head b{font-size:15.5px}dialog .content{padding:12px 24px 32px}dialog h2{font-size:20px;margin:16px 0 8px}dialog h3{font-size:16px;margin:22px 0 6px}
dialog h4{font-size:11.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:14px 0 6px}.doc h4{font-size:14.5px;letter-spacing:0;text-transform:none;color:var(--fg)}
.claim{border:1px solid var(--line);border-radius:8px;padding:16px 18px;margin:14px 0;background:var(--bg)}
.claim header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin-bottom:6px}.claim .id{text-decoration:none;color:inherit}.statement{font-size:15.5px;font-weight:500;line-height:1.5}
.workload{border:1px solid var(--line);border-radius:8px;padding:14px 18px;margin:12px 0}.workload header{display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between}
.changes{list-style:none;padding:0;margin:0}.changes li{display:grid;grid-template-columns:120px 1fr;gap:4px 16px;padding:11px 0;border-top:1px solid var(--line);margin:0}
.changes li:first-child{border-top:0}.changes .when{color:var(--muted);font-size:13px;font-variant-numeric:tabular-nums}.changes .meta{color:var(--muted);font-size:13px}
.rels{list-style:none;padding:0;margin:0}.rels li{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:baseline;padding:10px 20px;border-top:1px solid var(--line);margin:0}.rels li:first-child{border-top:0}
.rels .tag{font-weight:600;min-width:150px}.rels .when{margin-left:auto;color:var(--muted);font-size:13px}
.card-title{font-size:15px;margin:0 0 6px}
.verdict{font-size:18px;font-weight:600;margin:0 0 6px;letter-spacing:-.01em}.verdict.ok{color:var(--ok)}.verdict.bad{color:var(--bad)}
.days{display:grid;grid-template-columns:repeat(30,1fr);gap:3px;margin:14px 0 6px}.days span{height:24px;border-radius:3px}
.days .ok,.days-key .ok{background:color-mix(in srgb,var(--ok) 75%,transparent)}.days .bad,.days-key .bad{background:var(--bad)}
.days .gap,.days-key .gap{background:color-mix(in srgb,var(--warn) 60%,transparent)}.days .none,.days-key .none{border:1px dashed var(--line);background:transparent}
.days-key{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12.5px;color:var(--muted);margin:0}.days-key span{display:flex;align-items:center;gap:6px}
.days-key i{display:inline-block;width:12px;height:12px;border-radius:2px}.days-key .days-span{margin-left:auto}
.back{display:inline-block;margin:0 0 16px;text-decoration:none;font-size:14px;font-weight:500}
footer{margin-top:48px;padding-top:20px;border-top:1px solid var(--line);color:var(--muted);font-size:13px;line-height:1.6}
"""


SCRIPT = """<script>
(function () {
  var root = document.documentElement;
  function currentTheme() {
    var saved = root.getAttribute("data-theme");
    if (saved) { return saved; }
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  function syncToggle(theme) {
    var toggle = document.getElementById("theme-toggle");
    if (toggle) { toggle.textContent = theme === "dark" ? "Light" : "Dark"; toggle.setAttribute("aria-label", "Switch to " + (theme === "dark" ? "light" : "dark") + " theme"); }
  }
  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    syncToggle(theme);
  }
  try {
    var stored = localStorage.getItem("visibility-theme");
    if (stored === "light" || stored === "dark") { applyTheme(stored); }
    else { syncToggle(currentTheme()); }
  } catch (e) { syncToggle(currentTheme()); }
  var toggle = document.getElementById("theme-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      var next = currentTheme() === "dark" ? "light" : "dark";
      applyTheme(next);
      try { localStorage.setItem("visibility-theme", next); } catch (e) {}
    });
  }
  document.querySelectorAll("button[data-copy],button[data-copy-url]").forEach(function (button) {
    var label = button.textContent;
    button.addEventListener("click", function () {
      function say(word) { button.textContent = word; setTimeout(function () { button.textContent = label; }, 1600); }
      var done;
      if (button.dataset.copy) {
        done = navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent);
      } else {
        // The text is fetched inside the clipboard item, so that the copy still belongs to this click.
        var text = fetch(button.dataset.copyUrl).then(function (response) {
          if (!response.ok) { throw new Error(response.status); }
          return response.text();
        }).then(function (body) { return new Blob([body], {type: "text/plain"}); });
        try { done = navigator.clipboard.write([new ClipboardItem({"text/plain": text})]); } catch (e) { done = Promise.reject(e); }
      }
      done.then(function () { say("Copied"); }, function () { say("Copy failed: use the link"); });
    });
  });
  document.querySelectorAll(".ago[data-at]").forEach(function (el) {
    var seconds = (Date.now() - Date.parse(el.dataset.at)) / 1000;
    if (!(seconds >= 0)) { return; }
    var minutes = Math.round(seconds / 60), hours = Math.round(seconds / 3600), days = Math.round(seconds / 86400);
    var text = minutes < 90 ? minutes + (minutes === 1 ? " minute" : " minutes")
      : hours < 48 ? hours + " hours" : days + " days";
    el.textContent = el.dataset.stale ? text + " ago, at " : "signed " + text + " ago";
    if (el.dataset.stale && seconds > Number(el.dataset.stale)) { el.parentNode.classList.add("stale"); }
  });
  function show() {
    var target = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (!target) { return; }
    var flow = target.closest(".flow");
    if (flow) { pick(flow.id); }
    var sheet = target.closest("dialog");
    if (sheet && !sheet.open) { sheet.showModal(); }
    if (target !== sheet) { target.scrollIntoView(); }
  }
  function pick(id) {
    document.querySelectorAll(".flow").forEach(function (flow) { flow.classList.toggle("on", flow.id === id); });
    document.querySelectorAll(".tabs button").forEach(function (tab) { tab.setAttribute("aria-selected", String(tab.dataset.flow === id)); });
  }
  document.querySelectorAll(".tabs button").forEach(function (tab) { tab.addEventListener("click", function () { pick(tab.dataset.flow); }); });
  document.querySelectorAll("dialog").forEach(function (sheet) {
    sheet.addEventListener("close", function () { history.replaceState(null, "", location.pathname + location.search); });
    sheet.addEventListener("click", function (event) { if (event.target === sheet) { sheet.close(); } });
  });
  window.addEventListener("hashchange", show);
  show();
})();
</script>"""
KEY = [("repo", "A repository's code at a pinned version"), ("box", "Attested confidential VM"), ("evidence", "Artifact or evidence anyone can fetch"),
       ("private", "Operated by Phala, not attested"), ("party", "Outside Phala")]
DOC_TITLES = {"README.md": "Scope, levels and what is not covered yet", "concepts.md": "Concepts", "mental-model.md": "Mental model",
              "data.md": "Data: what is protected and what Phala can see"}


def spec_link(target):
    """Where a link between specification files points on the page."""
    if target.startswith(("https://", "#")):
        return target
    if target.startswith("contracts/"):
        name = target[len("contracts/"):].removesuffix(".md")
        return f"#contract-{name}" if name else "#contracts"
    if target.startswith(("flowcharts", "flows.json")):
        return "#flows"
    return {"claims.json": "#contracts", "repos.json": "#repos"}.get(target, "#doc-" + target.removesuffix(".md"))


def summary(text):
    """The first paragraph of a Markdown document, after its title."""
    for block in re.split(r"\n\s*\n", re.sub(r"<!--.*?-->", "", text, flags=re.S)):
        block = " ".join(block.split())
        if block and not block.startswith(("#", "|", "-", "```")):
            return block
    return ""


def first_sentence(text):
    return re.match(r".*?[.!?](?=\s|$)", text, flags=re.S).group(0) if re.search(r"[.!?](\s|$)", text) else text


def sheet(name, title, body):
    return (f'<dialog id="{name}"><div class="head"><b>{html.escape(title)}</b>'
            f'<form method="dialog"><button>Close</button></form></div><div class="content">{body}</div></dialog>')


def short_date(at):
    return datetime.datetime.fromisoformat(at.replace("Z", "+00:00")).strftime("%b %-d, %Y") if at else ""


def latest_release(repository, repo_releases):
    found = (repo_releases or {}).get("repos", {}).get(repository) or []
    return found[0] if found else None


def release_text(release):
    return html.escape(release["tag"]) + (f' · {short_date(release["published_at"])}' if release["published_at"] else "")


def revision_summary(files, before):
    """What a revision changed in the specification, as short phrases. `before` is the previous revision's files."""
    def claims(snapshot):
        return {claim["id"]: claim for claim in json.loads(snapshot["claims.json"])["claims"]} if "claims.json" in snapshot else {}

    def repositories(snapshot):
        return {repo["repository"] for repo in json.loads(snapshot["repos.json"])["repos"]} if "repos.json" in snapshot else set()

    def listed(word, names):
        names = sorted(names)
        return f"{word} " + ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")

    now, then = claims(files), claims(before or {})
    if before is None:
        return [f"First revision: {len(now)} claims, {len(repositories(files))} repositories."]
    out = []
    for word, names in (("Claims added:", now.keys() - then.keys()), ("Claims removed:", then.keys() - now.keys()),
                        ("Claims reworded:", {name for name in now.keys() & then.keys() if now[name] != then[name]}),
                        ("Repositories added:", repositories(files) - repositories(before)),
                        ("Repositories removed:", repositories(before) - repositories(files))):
        if names:
            out.append(listed(word, names) + ".")
    prose = sorted(name for name in files.keys() | before.keys()
                   if name.endswith(".md") and "/" not in name and files.get(name) != before.get(name))
    if prose:
        out.append("Background text changed: " + ", ".join("overview" if name == "README.md" else name.removesuffix(".md") for name in prose) + ".")
    drawings = {name for name in files.keys() | before.keys() if name.startswith(("flowcharts/", "flows.json")) and files.get(name) != before.get(name)}
    if drawings:
        out.append("Diagrams changed.")
    return out or ["Only the layout of the data changed; no claim, repository or text did."]


def changes_html(revisions, current, base):
    """Every revision, newest first: when, what, what caused it, and where to read it as it was."""
    if not revisions:
        return '<p class="note">No committed revision yet.</p>'
    items = []
    for index, revision in enumerate(revisions):
        here = current is not None and revision["revision"] == current["revision"]
        href = base if index == 0 else f'{base}r/{revision["revision"]}/'
        cause = "".join(f"{html.escape(revision[key])} · " for key in ("event", "decision") if revision[key])
        before = revisions[index + 1]["files"] if index + 1 < len(revisions) else None
        summary = " ".join(html.escape(phrase) for phrase in revision_summary(revision["files"], before))
        items.append(f'<li><span class="when">{date(revision["at"])}</span><div>{summary}'
                     f'<br><span class="meta">{cause}<a href="{href}">read revision <code>{revision["revision"]}</code></a>'
                     f'{" (latest)" if index == 0 else ""}{" (shown)" if here and index else ""} · '
                     f'<a href="{SELF_URL}/commit/{revision["commit"]}">what changed</a></span></div></li>')
    shown, rest = items[:6], items[6:]
    more = f'<details><summary>{len(rest)} earlier revisions</summary><ol class="changes">{"".join(rest)}</ol></details>' if rest else ""
    return f'<ol class="changes">{"".join(shown)}</ol>{more}'


def release_steps(release):
    """The evidence of one accepted release, as steps of a chain: its signatures, its images, its weights and OS image."""
    code = lambda value: f"<code>{html.escape(value)}</code>"  # noqa: E731
    short = lambda value: f'<code class="hash" title="{html.escape(value)}">{html.escape(value[:12])}</code>'  # noqa: E731
    steps = [("ok", f"Release {release['release']} is signed and on the accepted list",
              f'<a href="{html.escape(release["url"])}">{code(release["release"])}</a> of workload {code(release["workload"])}, built from commit '
              f'{code(release["source_commit"][:12])}. '
              + (f'Signed {utc_text(release["signed_at"])}, the time its signature entered the public transparency log. '
                 if release.get("signed_at") else "")
              + f'Accepted list sequence {release["accepted_sequence"]}. Both signatures were verified when this page was built.',
              "<code>gh attestation verify measurements.json</code> with the release workflow's identity at that tag.")]
    rows, attested = [], 0
    for image in release["images"]:
        built = image.get("provenance")
        attested += bool(built)
        source = (f'built by {code(built["repository"])} at {code(built["ref"].removeprefix("refs/tags/"))}, attested' if built
                  else "third party: pinned by digest only")
        rows.append(f'<tr><td>{code(image["repository"] + ":" + image["tag"])}</td><td><code class="hash" title="{html.escape(image["digest"])}">{html.escape(image["digest"][7:19])}</code></td><td>{source}</td></tr>')
    steps.append(("ok", "Its images are pinned by digest",
                  f"{attested} of {len(release['images'])} also carry a verified build attestation, which names the source they were built from. "
                  f'The rest are third-party images.<div class="scroll"><table><thead><tr><th>Image</th><th>Digest</th><th>Provenance</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>',
                  "<code>gh attestation verify oci://IMAGE@DIGEST -R SOURCE_REPOSITORY --cert-identity https://github.com/SOURCE_REPOSITORY/WORKFLOW@REF</code>"))
    weights = release.get("weights")
    if weights:
        download = release["url"].replace("/releases/tag/", "/releases/download/")
        rows = "".join(f'<tr><td>{code(name)}</td><td>{code(set_["repository"])}</td><td>{short(set_["revision"])}</td>'
                       f'<td><a href="{html.escape(download)}/{html.escape(set_["manifest"])}">{short(set_["manifest_sha256"])}</a></td></tr>'
                       for name, set_ in sorted(weights.items()))
        steps.append(("ok", "Model weights are checked file by file; the OS image is pinned",
                      "The measured compose holds a manifest of each weight file's SHA-256, and the serving container checks the model "
                      "directory against it on every start, before the engine runs. "
                      f'OS image {code(release["os"]["name"])}.<div class="scroll"><table><thead><tr><th>Weights</th><th>Repository</th>'
                      f'<th>Revision</th><th>Manifest</th></tr></thead><tbody>{rows}</tbody></table></div>',
                      "Check the manifest asset's SHA-256, then rebuild it from the Hugging Face repository at that revision."))
    else:
        revs = release.get("model_revisions") or []
        pinned = ("Weights at revision " + ", ".join(code(revision[:12]) for revision in revs) + "; ") if revs else ""
        steps.append(("ok", "Model weights and OS image are pinned",
                      f"{pinned}OS image {code(release['os']['name'])}.",
                      "Both are in the measured compose and in <code>measurements.json</code>."))
    return steps


# What the page says of the machines in one status, after "It", "Each" or "1 of them" (first) or "2 of them" (second).
MACHINES_SAY = {
    "accepted": ("runs the compose of an accepted release: the hash in its hardware quote is the one that release's public source produces.",
                 "run the compose of an accepted release: the hash in their hardware quotes is the one that release's public source produces."),
    "not-accepted": ("runs the compose of a release that is not on the accepted list: it was revoked, or is not accepted yet.",
                     "run the compose of a release that is not on the accepted list: it was revoked, or is not accepted yet."),
    "unknown": ("runs a compose that no release in confidential-models produces. Until it is redeployed from an accepted release, "
                "nothing on this page describes what it runs.",
                "run a compose that no release in confidential-models produces. Until they are redeployed from an accepted release, "
                "nothing on this page describes what they run."),
    "untracked": ("is a genuine TEE, by the hardware quote the gateway verified, and the hash of what it runs is public. Its source is "
                  "not in confidential-models yet, so that hash cannot be tied to public code.",
                  "are genuine TEEs, by the hardware quotes the gateway verified, and the hashes of what they run are public. Their "
                  "source is not in confidential-models yet, so those hashes cannot be tied to public code."),
}


def machines_sentences(machines):
    """Two or three plain sentences about the Phala machines the gateway holds a session with for one model."""
    total = len(machines)
    if not total:
        return ("The gateway lists this model with Phala as a provider, but holds no session with a Phala machine for it now, "
                "so no request for it reaches one.")
    out = [f"For this model the gateway holds a verified session with {'one' if total == 1 else total} of Phala's machines."]
    for status in WORST_FIRST:
        count = sum(machine["status"] == status for machine in machines)
        if count:
            who = ("It" if total == 1 else "Each") if count == total else f"{count} of them"
            out.append(f"{who} {MACHINES_SAY[status][count > 1 and count < total]}")
    return " ".join(out)


CANARY_SELFTEST_STALE = 26 * 3600  # the self-test runs daily; past this the alarm path is not proven
CANARY_DAYS = 30


def canary_day(summary):
    """The day the canary summary was written, as a date."""
    return datetime.date.fromisoformat(summary["generated_at"][:10])


def canary_model(summary, model):
    """(dot, sentence) on one model's canary requests, for its row; None when the summary does not name it."""
    if not summary:
        return None
    reasons = {entry["model"]: entry["reason"] for entry in summary.get("not_covered", [])}
    if model in reasons:
        return "idle", f"Not covered yet: the model {html.escape(reasons[model])}, and a decoy travels in text."
    entry = next((entry for entry in summary.get("models", []) if entry["model"] == model), None)
    if not entry:
        return None
    used = [use for use in summary.get("uses", []) if use["model"] == model]
    if used:
        last = used[-1]
        return "bad", (f"A decoy key sent to this model on {html.escape(last['sent_on'])} was used, first at "
                       f"{utc_text(last['first_used_at'])}: {last['calls']} calls so far. See Canary requests below.")
    if not entry["ok"]:
        since = f" since {utc_text(entry['last_ok_at'])}" if entry.get("last_ok_at") else " yet"
        return "part", f"No request carrying a decoy key has reached this model{since}."
    return "ok", (f"Every hour a request carrying a decoy AWS key reaches this model, the last at "
                  f"{utc_text(entry['last_ok_at'])}. None of its keys has been used.")


def canary_html(summary, base):
    """Step "canary requests": the verdict, thirty days at a glance, only what is wrong, and the uses."""
    code = lambda value: f"<code>{html.escape(value)}</code>"  # noqa: E731
    today = canary_day(summary)
    since = datetime.date.fromisoformat(summary["watching_since"])
    watched = (today - since).days + 1
    models, uses = summary.get("models", []), summary.get("uses", [])
    if uses:
        last = uses[-1]
        verdict = (f'<p class="verdict bad">A decoy key for {code(last["model"])} was used on {last["first_used_at"][:10]}.</p>'
                   + (f'<p class="note">{len(uses)} decoy keys have been used since {since.isoformat()}.</p>' if len(uses) > 1 else ""))
    else:
        verdict = (f'<p class="verdict ok">No decoy key has been used in the {watched} {"day" if watched == 1 else "days"} '
                   f'since {since.isoformat()}.</p>')
    seen = summary.get("selftest_seen_at")
    proof = (f'<p class="observed">The alarm was last proven to work {ago(seen, stale=CANARY_SELFTEST_STALE)}'
             f'<time datetime="{html.escape(seen)}">{utc_text(seen)}</time>: the daily self-test used a test key, and the '
             'detector saw it.<span class="late"> That is more than a day ago: until the next self-test passes, a used key '
             'could go unnoticed.</span></p>') if seen else (
             '<p class="observed stale">The self-test has not passed yet, so the alarm is not proven to work.</p>')
    states = {entry["day"]: entry for entry in summary.get("days", [])}
    cells = []
    for back in range(CANARY_DAYS - 1, -1, -1):
        day = (today - datetime.timedelta(days=back)).isoformat()
        entry = states.get(day)
        if day < since.isoformat() or not entry:
            kind, label = "none", "not watched yet"
        elif entry["used"]:
            kind, label = "bad", "a decoy key was used"
        elif not entry["probed"] or not entry["selftest"]:
            kind, label = "gap", "probe or self-test missing"
        else:
            kind, label = "ok", "probed, alarm proven, no key used"
        cells.append(f'<span class="{kind}" title="{day}: {label}"></span>')
    strip = (f'<div class="days" role="img" aria-label="The last {CANARY_DAYS} days, one cell each">{"".join(cells)}</div>'
             f'<p class="days-key"><span><i class="ok"></i>no key used</span><span><i class="bad"></i>a key was used</span>'
             f'<span><i class="gap"></i>probe or self-test missing</span><span><i class="none"></i>not watched yet</span>'
             f'<span class="days-span">{CANARY_DAYS} days to {today.isoformat()}</span></p>')
    wrong = [f"No request carrying a decoy key has reached {code(entry['model'])}"
             + (f" since {utc_text(entry['last_ok_at'])}." if entry.get("last_ok_at") else " yet.")
             for entry in models if not entry["ok"]]
    uncovered = summary.get("not_covered", [])
    if uncovered:
        wrong.append("Not covered yet, because they take no text: " + ", ".join(code(entry["model"]) for entry in uncovered) + ".")
    exceptions = ("<ul>" + "".join(f"<li>{line}</li>" for line in wrong) + "</ul>") if wrong else (
        "<p>Every model on Phala's machines that takes text is covered.</p>")
    rows = "".join(f'<tr><td>{utc_text(use["first_used_at"])}</td><td>{code(use["model"])}</td><td>{html.escape(use["sent_on"])}</td>'
                   f'<td>{use["calls"]}</td></tr>' for use in reversed(uses))
    used = (f'<div class="card"><h3 class="card-title">Decoy keys that were used</h3><p class="note">Each key travels only in the '
            'requests of one model on one day, so a use says which requests were read.</p><div class="scroll"><table><thead><tr>'
            f'<th>First used</th><th>Model</th><th>Sent on</th><th>Calls</th></tr></thead><tbody>{rows}</tbody></table></div></div>'
            ) if uses else ""
    return (f'<div class="card canary">{verdict}<p class="note">Every hour each of the {len(models)} models on Phala\'s machines '
            f'that take text gets a request carrying a decoy AWS key.</p>{proof}{strip}</div>'
            f'<div class="card"><h3 class="card-title">What needs attention</h3>{exceptions}</div>{used}'
            '<p class="note">What this does not show: a canary samples, so no use does not mean nothing leaked; it catches '
            "whoever tries a key, not whoever only reads; and it is Phala's own record, which you cannot check from here "
            f'(<a href="#contract-canary">claims</a>). To check without trusting us, put a decoy key of your own in your '
            'requests.</p>')


def canary_markdown(summary):
    """The canary section for page.md."""
    today, since = canary_day(summary), summary["watching_since"]
    uses = summary.get("uses", [])
    lines = ["## Canary requests", "",
             f"What Phala's canary system reported at {summary['generated_at']} (claims `canary/*`, `declared`). Every hour each "
             "model on Phala's machines that takes text gets a request carrying a decoy AWS key; a use of one means the "
             "request was read somewhere on its way.", ""]
    if uses:
        lines += [f"Decoy keys used since {since}:", "", "| First used | Model | Sent on | Calls |", "| --- | --- | --- | --- |"]
        lines += [f"| {use['first_used_at']} | `{use['model']}` | {use['sent_on']} | {use['calls']} |" for use in uses]
    else:
        lines.append(f"No decoy key has been used from {since} to {today.isoformat()}.")
    lines += ["", f"The self-test last proved the alarm at {summary.get('selftest_seen_at') or 'never'}."]
    stale = [entry["model"] for entry in summary.get("models", []) if not entry["ok"]]
    if stale:
        lines.append("Not reached by a probe in the last hours: " + ", ".join(f"`{model}`" for model in stale) + ".")
    uncovered = [entry["model"] for entry in summary.get("not_covered", [])]
    if uncovered:
        lines.append("Not covered yet, because they take no text: " + ", ".join(f"`{model}`" for model in uncovered) + ".")
    return "\n".join(lines)


def model_html(entry, gateway, base, canary=None):
    """One model: a row that says what Phala's machines serving it run, and opens into the evidence and a check."""
    model, key, state = entry["id"], slug(entry["id"]), entry["state"]
    code = lambda value: f"<code>{html.escape(value)}</code>"  # noqa: E731
    short = lambda value: f'<code class="hash" title="{html.escape(value)}">{html.escape(value[:12])}</code>' if value else "none"  # noqa: E731
    text = machines_sentences(entry["machines"])
    if entry["machines"]:
        rows = "".join(f'<tr><td>{html.escape(machine["endpoint"])}</td><td>{short(machine["app_id"])}</td><td>{short(machine["compose_hash"])}</td>'
                       f'<td>{code(machine["release"]) if machine["release"] else "none"}</td>'
                       f'<td><span class="status {machine["status"]}">{STATE[machine["status"]]}</span></td></tr>' for machine in entry["machines"])
        text += ('<div class="scroll"><table><thead><tr><th>Endpoint</th><th>App</th><th>Compose hash</th><th>Release</th><th>Status</th></tr></thead>'
                 f"<tbody>{rows}</tbody></table></div>")
    ask = html.escape(gateway + live.model_sessions_path(model))
    dot = {"accepted": "ok", "not-accepted": "bad", "unknown": "bad", "untracked": "part", "idle": "idle"}[state]
    steps = [(dot, "Phala's machines that serve this model", text,
              f'<a href="{ask}">ask the gateway now</a> (read it over a connection pinned to the gateway\'s attested key), and '
              "<code>python3 tools/render.py hash WORKLOAD</code> at the release tag.")]
    line = canary_model(canary, model)
    if line:
        steps.append((line[0], "Canary requests", line[1], '<a href="#canary">Canary requests</a>, from Phala\'s canary system\'s summary.'))
    for release in entry["releases"]:
        steps += release_steps(release)
    items = "".join(f'<li class="{dot}"><h4>{html.escape(title)}</h4><p>{text}</p><p class="how">Check: {how}</p></li>'
                    for dot, title, text, how in steps)
    tags = sorted({machine["release"] for machine in entry["machines"] if machine["release"]})
    tag = "<br>".join(code(tag) for tag in tags) or "—"
    signed = ago(entry["releases"][0]["signed_at"]) if len(tags) == 1 and len(entry["releases"]) == 1 and entry["releases"][0].get("signed_at") else ""
    return (f'<details class="run" id="run-{key}"><summary>'
            f'<span class="run-title"><span><b>{html.escape(model)}</b></span></span>'
            f'<span class="status {state}">{STATE[state]}</span><span class="rel">{tag}{signed}</span></summary>'
            f'<div class="inside"><ol class="chain">{items}</ol><p><button type="button" data-copy-url="{base}tasks/{html.escape(model)}.md">'
            f'Copy this check for your agent</button> <a href="{base}tasks/{html.escape(model)}.md">tasks/{html.escape(model)}.md</a></p>'
            '</div></details>')


def running_html(release_document, live_result, base, canary=None):
    """Step "what is running now": three sentences (when it was read, a summary, what it covers), then one row per model."""
    gateway = (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)
    found = model_rows(release_document, live_result)
    if not found:
        return '<div class="card"><p class="note">No reading of the gateway is included in this build.</p></div>'
    count = lambda *states: sum(entry["state"] in states for entry in found)  # noqa: E731
    parts = [f"{number} {one if number == 1 else many}" for number, one, many in (
        (count("accepted"), "runs an accepted release", "run an accepted release"),
        (count("not-accepted", "unknown"), "does not run an accepted release", "do not run an accepted release"),
        (count("untracked"), "is a verified TEE whose code is not tracked yet", "are verified TEEs whose code is not tracked yet"),
        (count("idle"), "has no machine serving now", "have no machine serving now")) if number]
    summary = f"The gateway lists {len(found)} {'model' if len(found) == 1 else 'models'} with Phala's machines"
    if len(found) > 1 and count("accepted") == len(found):
        summary += ". All of them run an accepted release."
    else:
        summary += f": {'; '.join(parts)}."
    at = live_result["observed_at"]
    intro = (f'<p class="observed">The gateway was read {ago(at, stale=7200)}<time datetime="{html.escape(at)}">{utc_text(at)}</time>.'
             '<span class="late"> That is more than two hours ago: the hourly refresh has not run, so this may be out of date.</span></p>'
             f'<p class="note">{summary}</p>'
             f'<p class="note">{rich(scope_text(gateway, mixed(found)))}</p>')
    rows = "".join(model_html(entry, gateway, base, canary) for entry in found)
    return (f'{intro}<div class="card runs"><div class="runhead"><span>Model</span><span>Phala\'s machines</span>'
            f'<span>Release</span></div>{rows}</div>')


def page(files, revision, revisions, base="", release_document=None, live_result=None, repo_pages=False, repo_releases=None,
         canary=None):
    """One revision of the specification as a page. `base` is the path back to the site root."""
    claims = json.loads(files["claims.json"])
    repos = json.loads(files["repos.json"])
    latest = not revisions or revision is None or revision["revision"] == revisions[0]["revision"]
    sheets = []

    def repo_href(name):
        return f'{base}repo/{repo_slug(name)}.html' if repo_pages else None

    # 1. what is running now
    canary = canary if latest else None
    running = running_html(release_document, live_result, base, canary) if latest else ""
    # 2. what can be checked, and what is taken on trust: three numbers, then the claims by subject
    tiles = "".join(f'<div class="col {level}"><div class="n">{sum(c["level"] == level for c in claims["claims"])}</div>'
                    f'<h3>{html.escape(LEVEL_HEADING[level])}</h3></div>' for level in spec.LEVELS)
    subjects = []
    for subject, info in claims["subjects"].items():
        mine = [c for c in claims["claims"] if c["id"].split("/")[0] == subject]
        counts = " ".join(f'<span class="level {level}">{sum(c["level"] == level for c in mine)} {LEVEL_SHORT[level]}</span>'
                          for level in spec.LEVELS if any(c["level"] == level for c in mine))
        legend = "".join(f'<li><span class="level {level}">{level}</span> {html.escape(LEVEL_HEADING[level])}</li>' for level in spec.LEVELS)
        sheets.append(sheet(f"contract-{subject}", info["title"],
                            f'<p>{rich(info["intro"])}</p><ul class="legend">{legend}</ul>'
                            + "".join(claim_html(c) for c in mine)))
        subjects.append(f'<a class="row" href="#contract-{subject}"><h3>{html.escape(info["title"])}</h3>'
                        f'<p>{rich_plain(first_sentence(info["intro"]))}<span class="counts">{counts}</span></p><span class="arrow" aria-hidden="true">&rarr;</span></a>')

    # reference: how it works
    found_flows = flows(files)
    flows_html = ""
    if found_flows:
        tabs, panels = [], []
        for index, one in enumerate(found_flows):
            tabs.append(f'<button type="button" role="tab" data-flow="flow-{one["id"]}" aria-selected="{str(index == 0).lower()}">'
                        f'{html.escape(one["title"])}</button>')
            steps = "".join(f"<li>{md.inline(step)}</li>" for step in one["steps"])
            panels.append(f'<div class="flow{" on" if index == 0 else ""}" id="flow-{one["id"]}" role="tabpanel">'
                          f'<p class="note">{html.escape(one["summary"])}</p><div class="svg">{flow.svg(one)}</div>'
                          f'<ol class="steps">{steps}</ol></div>')
        key = "".join(f'<span><i class="sw sw-{kind}"></i>{html.escape(text)}</span>' for kind, text in KEY)
        flows_html = (f'<section class="sec" id="flows"><header><h2>How it works</h2></header><div class="body pad">'
                      f'<div class="tabs" role="tablist">{"".join(tabs)}</div>{"".join(panels)}<div class="key">{key}</div></div></section>')

    # reference: background documents
    background = []
    for name, text in documents(files):
        stem = name.removesuffix(".md")
        title = DOC_TITLES.get(name) or (re.search(r"^#\s+(.+)$", text, re.M) or [None, stem])[1]
        body = md.to_html(re.sub(r"\A\s*#\s+.*\n", f"# {title}\n", text, count=1), spec_link, shift=1, prefix=f"{stem}-")
        sheets.append(sheet(f"doc-{stem}", title, f'<div class="doc">{body}</div>'))
        background.append(f'<a class="row" href="#doc-{stem}"><h3>{html.escape(title)}</h3><p>{unlinked(summary(text))}</p><span class="arrow" aria-hidden="true">&rarr;</span></a>')

    # reference: repositories
    groups = {}
    for repo in repos["repos"]:
        groups.setdefault(repo.get("group", "Repositories"), []).append(repo)
    group_cols, col_weights = [[], []], [0, 0]
    for title, members in groups.items():
        rows = []
        for repo in members:
            release = latest_release(repo["repository"], repo_releases)
            inner = (f'<div class="top"><span class="name">{html.escape(repo["repository"])}</span>'
                     f'<span class="rel">{release_text(release) if release else ("not public" if repo["source"] != "public" else "")}</span></div>'
                     f'<p class="desc">{rich_plain(repo["role"])}</p>')
            rows.append(f'<a class="repo" href="{repo_href(repo["repository"])}">{inner}</a>' if repo_pages else f'<div class="repo">{inner}</div>')
        card = (f'<div class="group"><header><h3>{html.escape(title)}</h3><span>{len(members)} '
                f'{"repository" if len(members) == 1 else "repositories"}</span></header>{"".join(rows)}</div>')
        pick = 0 if col_weights[0] <= col_weights[1] else 1
        group_cols[pick].append(card)
        col_weights[pick] += len(members) + 1
    group_cards = [f'<div class="group-col">{"".join(col)}</div>' for col in group_cols if col]
    in_tcb = sum(repo["tcb"] for repo in repos["repos"])
    everything = inventory_html(repos, repo_releases, repo_href if repo_pages else None)

    if revision:
        chip = f'{"Revision" if latest else "Past revision"} {revision["revision"]} · {date(revision["at"])}'
    else:
        chip = "Uncommitted changes"
    past = "" if latest else (f'<div class="past">You are reading a past revision ({date(revision["at"])}). What is running now is on the '
                              f'<a href="{base}">latest revision</a>.</div>')
    markdown = page_markdown(files, revision, release_document if latest else None, live_result if latest else None,
                             repo_releases if latest else None, canary)
    step_running = ('<div class="step" id="running"><div><h2>What is running now</h2><p>For each model you can call: whether '
                    "Phala's machines that serve it run code Phala has accepted. Open a row for the evidence, down to the source of "
                    f'its images, and a check to hand to your agent.</p></div></div>{running}') if latest else ""
    step_canary = ('<div class="step" id="canary"><div><h2>Canary requests</h2><p>Every hour a probe sends each model on '
                   "Phala's machines a request that carries a decoy AWS key, as a customer would. Nobody who handles requests "
                   "honestly uses a key found in one: a use means the request was read and kept somewhere on its way.</p></div></div>"
                   + canary_html(canary, base)) if canary else ""
    nav_links = (('<a href="#running">Running now</a>' if latest else '') + ('<a href="#canary">Canaries</a>' if canary else '')
                 + '<a href="#claims">Claims</a><a href="#changes">Changes</a><a href="#flows">How it works</a><a href="#repos">Repositories</a>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(TITLE)}</title><link rel="icon" href="{base}favicon.ico"><style>{CSS}</style></head>
<body>
<div class="bar"><a class="brand" href="{base or './'}">{LOGO}<span>Confidential inference</span></a>
<nav class="nav" aria-label="Page sections">{nav_links}</nav>
<div class="bar-right"><button class="theme-btn" id="theme-toggle" type="button" aria-label="Toggle theme">Theme</button><a href="#changes"><button type="button">{html.escape(chip)}</button></a></div></div>
<main>
<div class="hero"><p class="eyebrow">Confidential Inference Transparency</p><h1>{html.escape(TITLE)}</h1><p class="lead">{html.escape(LEAD)}</p></div>
{past}

<section class="agent" id="agent"><h2>Start here: give this page to your agent</h2>
<p>You should not have to trust a web page, and you should not have to do the cryptography by hand. Copy this page and
paste it into your own AI agent. It gets the models Phala's machines serve right now, the check step by step, the
releases Phala has accepted, and every claim with its evidence. It will ask which model you use, run the check and tell
you what passed.</p>
<div class="acts"><button class="primary" type="button" data-copy="page-md">Copy page as Markdown</button>
<a href="page.md">or fetch <code>page.md</code></a></div>
<p class="note">It verifies the gateway, verifies the hardware quote of each of Phala's machines that serve your model, checks the
signatures of the releases and recomputes their hashes from source, and reports the claims that rest on Phala's word as not checked.
An agent that cannot run commands is told to report nothing as passed.</p>
<noscript><p>The copy buttons need a script. Without it, use <a href="page.md">page.md</a>.</p></noscript></section>

{step_running}

{step_canary}

<div class="step" id="claims"><div><h2>What you can check, and what you must take on trust</h2>
<p>{len(claims["claims"])} claims. Each says how far it can be checked; open a subject to read them with their evidence and steps.</p></div></div>
<div class="cols">{tiles}</div>
<div class="card rows">{"".join(subjects)}</div>

<div class="step" id="changes"><div><h2>What changed, and when</h2>
<p>Every change to the claims, repositories or text is a revision. Each can be read as it was.</p></div></div>
<div class="card">{changes_html(revisions, revision, base)}</div>

<div class="ref" id="reference"><h2>Reference</h2></div>

{flows_html}

<section class="sec" id="background"><header><h2>Background reading</h2></header><div class="body">{"".join(background)}</div></section>

<section class="sec" id="repos"><header><h2>Repositories</h2><p>{in_tcb} public repositories are in the trusted base:
their code runs where it can reach protected data, so a release of one can change what is true of the service.</p></header>
<div class="groups">{"".join(group_cards)}</div>{everything}</section>

<footer>For programs: <a href="{base}llms.txt"><code>llms.txt</code></a> lists this site's machine-readable files.
Built from <a href="{SELF_URL}">{SELF_URL.removeprefix('https://')}</a>. Workload sources and releases:
<a href="{MODELS_URL}">{MODELS_URL.removeprefix('https://')}</a>.</footer>
</main>
{"".join(sheets)}
<script type="text/plain" id="page-md">{html.escape(markdown, quote=False)}</script>
{SCRIPT}
</body></html>
"""


def listed_elsewhere(repos, repo_releases):
    """{organisation: [inventory entries not in repos.json]}, or None when no inventory was given."""
    inventory = (repo_releases or {}).get("inventory")
    if not inventory:
        return None
    known = {repo["repository"].lower() for repo in repos["repos"]}
    return {organisation: [repo for repo in found if repo["repository"].lower() not in known] for organisation, found in inventory.items()}


def inventory_html(repos, repo_releases, href=None):
    """Every public repository of the organisations, so that none is left unclassified."""
    others = listed_elsewhere(repos, repo_releases)
    if others is None:
        return ""
    total = sum(len(found) for found in repo_releases["inventory"].values())
    blocks = []
    for organisation, found in others.items():
        rows = "".join(
            f'<tr><td><a href="https://github.com/{html.escape(repo["repository"])}"><code>{html.escape(repo["repository"])}</code></a></td>'
            f'<td>{"archived" if repo["archived"] else "active"}</td><td>{html.escape(repo["description"])}</td></tr>' for repo in found)
        archived = sum(repo["archived"] for repo in found)
        blocks.append(f'<details><summary><code>{html.escape(organisation)}</code>: {len(found)} other public repositories '
                      f'({archived} archived)</summary><div class="scroll"><table><thead><tr><th>Repository</th><th>State</th>'
                      f'<th>Description</th></tr></thead><tbody>{rows}</tbody></table></div></details>')
    part = sum(repo["source"] == "public" for repo in repos["repos"])
    return (f'<div class="body pad" id="inventory"><p>The organisations '
            + ", ".join(f"<code>{html.escape(name)}</code>" for name in others)
            + f' have {total} public repositories. {part} are part of the service and are listed above. The other '
            f'{sum(len(found) for found in others.values())} are outside the trusted base: no gateway or workload release pins them. '
            f'They are listed here so that none is left unclassified.</p>{"".join(blocks)}</div>')


def unlinked(text):
    """Inline Markdown to HTML without links: for text that sits inside a link."""
    return re.sub(r"</?a\b[^>]*>", "", md.inline(re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", text)))


def rich_plain(text):
    """Like rich(), without links: for text that sits inside a link."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text, quote=False))


def repo_page(repo, files, release_document, repo_releases=None):
    """One repository: its releases, where it appears, and which contracts name it."""
    name = repo["repository"]
    claims = json.loads(files["claims.json"])
    appears = [one for one in flows(files) if name in flow_repos(one)]
    named = [c for c in claims["claims"] if mentions(name, json.dumps(c))]
    named += [c for c in claims["claims"] if c not in named and mentions(name, claims["subjects"][c["id"].split("/")[0]]["intro"])]
    found = (repo_releases or {}).get("repos", {}).get(name) or []
    release = found[0] if found else None
    link = (f'<a href="https://github.com/{html.escape(name)}">github.com/{html.escape(name)}</a>' if repo["source"] == "public"
            else "The source of this repository is not public.")
    badge = (f'<span class="badge {"cryptographic" if repo["tcb"] else "declared"}">'
             f'{"Trusted base" if repo["tcb"] else "Outside the trusted base"}</span>')
    reach = ("Its code runs where it can reach protected data, so a release of it can change what is true of the service."
             if repo["tcb"] else "Its code does not run where it can reach protected data.")
    rows = "".join(f'<li><a class="tag" href="{html.escape(item["url"])}"><code>{html.escape(item["tag"])}</code></a>'
                   f'<code>{html.escape((item["commit"] or "")[:8])}</code><span class="when">{short_date(item["published_at"])}</span></li>'
                   for item in found)
    if rows:
        releases_block = f'<ul class="rels">{rows}</ul>'
    else:
        releases_block = ('<div class="pad" style="padding:16px 20px"><p class="note">'
                          + ("This repository publishes no release." if repo["source"] == "public" else "Not public.") + "</p></div>")
    flow_list = "".join(f'<li><a href="../#flow-{one["id"]}">{html.escape(one["title"])}</a>: {html.escape(one["summary"])}</li>'
                        for one in appears)
    claim_list = "".join(f'<li><a href="../#{html.escape(c["id"])}"><code>{html.escape(c["id"])}</code></a> '
                         f'<span class="level {c["level"]}">{c["level"]}</span> {rich(c["claim"])}</li>' for c in named)
    accepted = ""
    if name == MODELS_URL.removeprefix("https://github.com/"):
        accepted = (f'<section class="sec"><header><h2>Accepted releases</h2></header>'
                    f'<div class="body pad">{releases_html(release_document)}</div></section>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(name)} · {TITLE}</title><link rel="icon" href="../favicon.ico"><style>{CSS}</style></head>
<body>
<div class="bar"><a class="brand" href="../">{LOGO}<span>Confidential inference</span></a>
<div class="bar-right"><button class="theme-btn" id="theme-toggle" type="button" aria-label="Toggle theme">Theme</button></div></div>
<main class="narrow">
<a class="back" href="../">&larr; All claims</a>
<h1>{html.escape(name)}</h1>
<p class="lead">{rich(repo["role"])}</p>
<p>{badge} {f'<code>{release_text(release)}</code> · ' if release else ''}{link}</p>
<p class="note">{reach}</p>
{accepted}
<section class="sec"><header><h2>Releases</h2></header><div class="body">{releases_block}</div></section>
<section class="sec"><header><h2>Where it appears in "How it works"</h2></header><div class="body pad">{f"<ul>{flow_list}</ul>" if flow_list else '<p class="note">None.</p>'}</div></section>
<section class="sec"><header><h2>Contracts that name it</h2></header><div class="body pad">{f"<ul>{claim_list}</ul>" if claim_list else '<p class="note">None.</p>'}</div></section>
</main>{SCRIPT}</body></html>
"""


def build(out, models=None, live_path=None, revisions=None, root=ROOT, repo_releases_path=None, canary_path=None):
    """Write the site. `revisions` defaults to the git history of specification/."""
    claims, repos = spec.load()
    found = spec.problems(claims, repos) + flow.problems(json.loads((spec.SPEC / "flows.json").read_text()))
    if found:
        raise SystemExit("\n".join(found))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = working_files(root)
    revisions = history(root) if revisions is None else revisions
    current = revisions[0] if revisions and revisions[0]["files"] == files else None
    release_document = releases(models) if models else None
    live_result = json.loads(Path(live_path).read_text()) if live_path else None
    repo_releases = json.loads(Path(repo_releases_path).read_text()) if repo_releases_path else None
    canary = json.loads(Path(canary_path).read_text()) if canary_path else None
    if canary and canary.get("schema") != "canary-summary/v1":
        raise SystemExit(f"{canary_path}: not a canary-summary/v1 document")
    if repo_releases:
        public = {repo["repository"].lower() for found in repo_releases["inventory"].values() for repo in found}
        missing = [repo["repository"] for repo in repos["repos"] if repo["source"] == "public" and repo["repository"].lower() not in public]
        if missing:
            raise SystemExit("repos.json names repositories that are not public in its organisations: " + ", ".join(missing))

    shown = revisions if current else [None] + revisions  # an uncommitted tree is listed before the history
    (out / "index.html").write_text(page(files, current, revisions, "", release_document, live_result, repo_pages=True,
                                         repo_releases=repo_releases, canary=canary))
    (out / "page.md").write_text(page_markdown(files, current, release_document, live_result, repo_releases, canary))
    for revision in shown[1:]:
        directory = out / "r" / revision["revision"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(page(revision["files"], revision, revisions, "../../"))
        (directory / "page.md").write_text(page_markdown(revision["files"], revision))
    (out / "tasks").mkdir(exist_ok=True)
    for entry in model_rows(release_document, live_result):
        if not SAFE_MODEL_ID.fullmatch(entry["id"]):  # the ID is the gateway's, and becomes a path
            raise SystemExit(f"the gateway lists a model whose ID cannot be a file path: {entry['id']!r}")
        path = out / "tasks" / f"{entry['id']}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(task_markdown(entry, (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)))
    (out / "repo").mkdir(exist_ok=True)
    for repo in repos["repos"]:
        (out / "repo" / f"{repo_slug(repo['repository'])}.html").write_text(repo_page(repo, files, release_document, repo_releases))

    (out / "llms.txt").write_text(llms_txt(claims))
    (out / "revisions.json").write_text(json.dumps({"schema": "revisions/v1", "source": SELF_URL, "revisions": [
        {key: revision[key] for key in ("revision", "commit", "at", "subject", "event", "decision")}
        | {"changes": revision_summary(revision["files"], revisions[index + 1]["files"] if index + 1 < len(revisions) else None),
           "page": "page.md" if index == 0 and current else f"r/{revision['revision']}/page.md"}
        for index, revision in enumerate(revisions)]}, indent=2) + "\n")
    for name in ("claims.json", "repos.json"):
        shutil.copyfile(spec.SPEC / name, out / name)
    shutil.copyfile(Path(__file__).resolve().parent / "favicon.ico", out / "favicon.ico")
    if release_document:
        (out / "releases.json").write_text(json.dumps(release_document, indent=2) + "\n")
    if live_result:
        (out / "live.json").write_text(json.dumps(live_result, indent=2, ensure_ascii=False) + "\n")
    if repo_releases:
        (out / "repo-releases.json").write_text(json.dumps(repo_releases, indent=2) + "\n")
    if canary:
        (out / "canary.json").write_text(json.dumps(canary, indent=2) + "\n")
    return sorted(path.name for path in out.iterdir())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--models", type=Path, help="clone of confidential-models, with tags")
    parser.add_argument("--live", type=Path, help="a live.json written by live.py")
    parser.add_argument("--repo-releases", type=Path, help="a repo-releases.json written by repo_releases.py")
    parser.add_argument("--canary", type=Path, help="the canary system's public summary, canary.json")
    args = parser.parse_args(argv)
    print(" ".join(build(args.out, args.models, args.live, repo_releases_path=args.repo_releases, canary_path=args.canary)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
