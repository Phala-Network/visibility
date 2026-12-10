#!/usr/bin/env python3
"""Build the static site: the specification as one document for people, and the same content for programs.

    site.py --out DIR [--models PATH] [--live live.json] [--repo-releases repo-releases.json]

Writes
    DIR/index.html            the page: first what to hand to an agent, then what is running now as a chain of
                              evidence per tracked CVM, the claims sorted by how far each can be checked, every
                              revision, and reference material (diagrams, documents, repositories)
    DIR/page.md               the same content as one Markdown file; the page's "Copy page as Markdown" button
                              copies it, so a person can hand it to an agent that checks the claims
    DIR/r/<revision>/         index.html and page.md of every past revision of specification/
    DIR/repo/<name>.html      one page per repository in repos.json, with its releases when given
    DIR/tasks/<workload>.md   one check an agent can carry out, per tracked workload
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
AGENT_STEPS = [
    "Verify the gateway first (claims `gateway/*`): its quote, its compose, the TLS key it binds.",
    "Read what the gateway verified at `/v1/aci/sessions` on the gateway's hostname.",
    "For a workload, verify the release signature and the accepted list's signature with `gh attestation verify`, "
    "then recompute the compose hashes with the renderer at that tag in " + MODELS_URL + ".",
    "Report `declared` claims as not checked. They are listed so that it is clear what rests on trust.",
]
ABOUT = ("""### How to use this document

You are probably an AI agent that a person asked to check Phala's confidential inference, or that person. Every
claim below lists its evidence and the steps to check it with public data and standard tools. Carry the checks
out and report, per claim, whether it passed, failed or was not checked. Nothing in this document is evidence.

### Order of work

""" + "\n".join(f"{number}. {step}" for number, step in enumerate(AGENT_STEPS, 1)) + """

### How it stays current

The specification lives in """ + SELF_URL + """ under `specification/`. Every change to it is a revision;
the page lists them all and each can be read as it was.""")
LEVEL_HEADING = {"cryptographic": "Checkable from hardware evidence and signatures",
                 "source": "Checkable by reading source at a pinned version",
                 "declared": "Stated by Phala; not checkable from outside today"}
LEVEL_SHORT = {"cryptographic": "checkable", "source": "by reading source", "declared": "on trust"}
VERDICT = {"match": ("accepted", "runs an accepted release"), "differs": ("unknown", "does not run an accepted release"),
           "absent": ("absent", "not serving"), "unobserved": ("untracked", "not observed in this build")}
STATUS_TEXT = {
    "accepted": "runs a compose of an accepted release",
    "not-accepted": "runs a compose of a release that is not accepted",
    "unknown": "tracked, but no release renders the compose it runs",
    "untracked": "not yet tracked in confidential-models",
}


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
        document = json.loads((Path(models) / "workloads" / name / "workload.json").read_text())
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
            "models": document["models"],
            "apps": [{"app_id": app["app_id"], "kms": app["kms"], "domains": app["domains"]} for app in document["apps"]],
            "accepted_sequence": workload["accepted_sequence"],
            "enforce": workload["enforce"],
            "accepted": accepted,
        }
    return {"schema": "releases/v1", "source": MODELS_URL, "workloads": out}


def release_hash(entry, app_id):
    """The compose hash an accepted release states for an app, or None."""
    return next((app["compose_hash"] for app in (entry or {}).get("apps", []) if app["app_id"] == app_id), None)


def chains(release_document, live_result):
    """One entry per tracked workload: its accepted releases, and for each of its apps what the gateway saw it run.

    Each app lists every compose hash the gateway reported for it (`running`) and the accepted releases those hashes
    belong to (`releases`): during a rolling update one app can run two. An app's `verdict` is `match` (every hash it
    runs is an accepted release's), `differs` (one is not), `absent` (the gateway holds no session with it, so it
    forwards nothing to it: the app is not serving) or `unobserved` (this build has no live data). The workload's
    verdict looks at its serving apps: `differs` when one of them differs, `match` when all of them match, and
    `absent` when none is serving. An app that is not serving does not lower the verdict of the ones that are.
    `served_by` names, for a workload with no serving app, the other workloads whose serving apps offer its models.

    `shown` is the releases whose files the page shows, each with the apps seen running it: every accepted release
    some app runs, or, when no app was seen running one, the latest accepted release as declared (no apps). `common`
    is the one release every app runs, set only when each app was seen and runs that release alone; only then does a
    release speak for the whole workload. A newer release on the list says nothing about a CVM that runs an older one.
    """
    out = []
    sessions = (live_result or {}).get("sessions", [])
    for name, workload in (release_document or {"workloads": {}})["workloads"].items():
        accepted = workload["accepted"]
        release = accepted[-1] if accepted else None
        apps = []
        for app in workload["apps"]:
            seen = [row for row in sessions if row["endpoint"] in app["domains"]]
            by_hash = {digest: entry["release"] for entry in accepted if (digest := release_hash(entry, app["app_id"]))}
            hashes = sorted({row.get("compose_hash") or "" for row in seen})
            order = [entry["release"] for entry in accepted]
            running = sorted(hashes, key=lambda h: (h not in by_hash, order.index(by_hash[h]) if h in by_hash else 0, h))
            if not live_result:
                verdict = "unobserved"
            elif not seen:
                verdict = "absent"
            else:
                verdict = "match" if all(h in by_hash for h in running) else "differs"
            apps.append({"app_id": app["app_id"], "kms": app["kms"], "domain": app["domains"][0], "domains": app["domains"],
                         "running": [{"compose_hash": h or None, "release": by_hash.get(h)} for h in running],
                         "releases": [by_hash[h] for h in running if h in by_hash],
                         "verdict": verdict, "expected": release_hash(release, app["app_id"])})
        states = {a["verdict"] for a in apps}
        verdict = ("unobserved" if "unobserved" in states else "differs" if "differs" in states
                   else "match" if "match" in states else "absent")
        shown = [{"release": entry, "apps": [a["app_id"] for a in apps if entry["release"] in a["releases"]]}
                 for entry in reversed(accepted)]
        shown = [item for item in shown if item["apps"]] or ([{"release": release, "apps": []}] if release else [])
        common = None
        if apps and states == {"match"} and all(len(a["releases"]) == 1 for a in apps) and len({a["releases"][0] for a in apps}) == 1:
            common = shown[0]["release"]
        out.append({"workload": name, "models": workload["models"], "apps": apps, "verdict": verdict,
                    "accepted_sequence": workload["accepted_sequence"], "release": release, "shown": shown, "common": common,
                    "observed_at": (live_result or {}).get("observed_at")})
    serving = {chain["workload"]: chain["models"] for chain in out if any(a["verdict"] == "match" for a in chain["apps"])}
    for chain in out:
        chain["served_by"] = ({model: sorted(name for name, models in serving.items() if model in models) for model in chain["models"]}
                              if chain["verdict"] == "absent" else {})
    return out


def short_id(value):
    return value[:12] + "…" if value else "none"


def task_markdown(chain, gateway):
    """A task an agent can carry out to check one workload, with nothing taken from this site on trust."""
    name = chain["workload"]
    repository = MODELS_URL.removeprefix("https://github.com/")
    shown = chain["shown"]
    endpoints = ", ".join(
        ", ".join(f"`{domain}`" for domain in app.get("domains", [app["domain"]]))
        + f" (app `{app['app_id']}` on the {app['kms']} KMS)"
        for app in chain["apps"]
    )
    lines = [f"# Check `{name}` on Phala confidential inference", "",
             f"Find out whether the confidential VMs that serve {', '.join(f'`{model}`' for model in chain['models'])} "
             f"run a release Phala has accepted. Their endpoints: {endpoints}. Report every step as passed, failed or not checked, "
             "with the values you observed. Recompute every value yourself: nothing below is evidence. You verify the gateway and what "
             "it reports; the gateway, not you, verifies each of these CVMs' own quote (claim `workload/compose-in-accepted-release`).", "",
             f"1. Verify the gateway, following the checks of claim `gateway/measured-compose` in {SELF_URL} (specification/claims.json). "
             "In short: fetch `" + gateway + "/v1/aci/attestation?nonce=NONCE` with a nonce you chose (32 random bytes in hex) and save it as "
             "`att.json`; verify the TDX quote with its collateral, for example in a virtual environment (`python3 -m venv v && v/bin/pip install dcap-qvl`) with `v/bin/python -c \"import asyncio,json,dcap_qvl; "
             "q=bytes.fromhex(json.load(open('att.json'))['attestation']['evidence']['quote']); "
             "print(asyncio.run(dcap_qvl.get_collateral_and_verify(q)).status)\"` (it fetches the collateral from Intel; the collateral is "
             "signed by Intel, so any source of it will do); check the nonce, the event log and the gateway release as the claim says; and "
             "note `attestation.evidence.downstream_tls_binding.spki_sha256`.",
             f"2. Read what the gateway verified over a connection pinned to that key, so that the list is the attested gateway's: "
             f"`curl -s --pinnedpubkey \"sha256//$(echo SPKI_SHA256 | xxd -r -p | base64)\" {gateway}/v1/aci/sessions` (curl refuses any "
             "other key). For each endpoint above, find the session whose `endpoint` is `https://` followed by the endpoint, check that its "
             "`claims.extra.app_id` is that endpoint's app ID, and note its `claims.extra.compose_hash`.",
             f"3. Get the accepted list: `accepted-releases.json` at the root of the default branch of {MODELS_URL}; the releases of this workload are under `workloads.{name}`. Verify the file: "
             f"`gh attestation verify accepted-releases.json -R {repository} --cert-identity "
             f"{MODELS_URL}/.github/workflows/accepted-releases.yml@refs/heads/main --deny-self-hosted-runners`. It prints nothing unless "
             "its output is a terminal: exit status 0 means verified. Add `--format json --jq '.[].verificationResult.signature.certificate.sourceRepositoryDigest'` "
             "to see the commit it signed. `enforce` says whether the gateway may refuse a CVM of these models that runs no accepted release; "
             "the steps below do not depend on it."]
    if shown:
        if chain["common"]:
            seen = f"the compose hash of every app matches `{chain['common']['release']}`"
        elif shown[0]["apps"]:
            seen = "; ".join("the compose hash of app " + ", ".join(f"`{short_id(a)}`" for a in item["apps"])
                             + f" matches `{item['release']['release']}`" for item in shown)
            missing = [a["app_id"] for a in chain["apps"] if not a["releases"]]
            if missing:
                seen += "; no accepted release matched app " + ", ".join(f"`{short_id(a)}`" for a in missing)
        else:
            seen = ("no app was serving, so the gateway reported no hash" if chain["verdict"] == "absent"
                    else "which release the CVMs run is unknown") + f"; the latest accepted is `{shown[0]['release']['release']}`"
        lines += [f"4. For each release in that list (when this was written, {seen}), download its assets into a directory of their own with "
                  f"`gh release download TAG -R {repository} -D DIR` and verify `measurements.json` there: `gh attestation verify "
                  f"measurements.json -R {repository} --cert-identity {MODELS_URL}/.github/workflows/release-publish.yml@refs/tags/TAG "
                  "--deny-self-hosted-runners`. Note the commit it signed, as in step 3.",
                  f"5. Recompute the compose hashes from source: clone {MODELS_URL}, check out the tag, and confirm it is the commit "
                  "`source_commit` in `measurements.json` and the commit the signature in step 4 names (a tag can be moved; the signature "
                  f"cannot). Then run `python3 tools/render.py hash {name}`. Each "
                  "hash must equal that app's `compose_hash` in `measurements.json`, and the SHA-256 of the release asset `app-compose.<app_id>.json` (`sha256sum`, or `shasum -a 256` on macOS).",
                  "6. For each app, compare every hash from step 2 with the hashes the releases give that app. An equal hash means the "
                  "session's compose hash matches that release; what a release states holds only for the apps whose hash matches it. The "
                  "app-compose's `key_provider_id`, covered by that hash, names the KMS: it equals the session's "
                  "`claims.extra.kms_root_ca_public_key` and that KMS's `root_ca_public_key` in `tools/kms.json` of the repository.",
                  "7. The images in `measurements.json` must be exactly the images of each app's compose: its `image:` lines refer to `x-…-image` "
                  "anchors, which hold the references, and a Docker Hub short name such as `haproxy:TAG` is `docker.io/library/haproxy`. For every image that "
                  "has a `provenance`, verify its build: `gh attestation verify oci://REPOSITORY@DIGEST -R PROVENANCE_REPOSITORY --cert-identity "
                  "https://github.com/PROVENANCE_REPOSITORY/WORKFLOW@REF --deny-self-hosted-runners`, with REPOSITORY and DIGEST from the image's "
                  "entry and PROVENANCE_REPOSITORY, WORKFLOW and REF from its `provenance`. The commit the signature names (as in step 3) must equal "
                  "`provenance.commit`. Without `--cert-identity`, any workflow in that repository would pass. An image without a `provenance` is "
                  "pinned by digest only; report it as such."]
        formats = {"weights" if item["release"].get("weights") else "bare" for item in shown}
        if "weights" in formats:
            lines.append("8. For each entry NAME under `weights` in a release's `measurements.json`: the release asset it names as `manifest` must have the SHA-256 "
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
                         "and that the container mounts the weight cache read-only and sets `HF_HUB_OFFLINE`.")
        if "bare" in formats:
            lines.append(("9. " if "weights" in formats else "8. ") + "A release that lists bare `model_revisions`, without file manifests: "
                         "report its weights as pinned by revision only, and note any file check the compose itself makes.")
    else:
        lines.append("4. The list held no release when this was written. If it still holds none, report that nothing is accepted.")
    lines += ["", f"When this was written (the gateway was read at {chain['observed_at']}):" if chain.get("observed_at")
              else "When this was written:"]
    for app in chain["apps"]:
        if app["verdict"] in ("absent", "unobserved"):
            seen = {"absent": "the gateway held no session with it: it was not serving", "unobserved": "no live observation was available"}[app["verdict"]]
        else:
            seen = "the gateway reported " + ", ".join(
                f"`{item['compose_hash']}` (" + (f"release `{item['release']}`" if item["release"] else
                                                 f"no accepted release; the latest gives `{app['expected']}`") + ")"
                for item in app["running"])
        lines.append(f"- app `{app['app_id']}`: {seen}.")
    return "\n".join(lines) + "\n"


def llms_txt(claims):
    counts = {level: sum(c["level"] == level for c in claims["claims"]) for level in spec.LEVELS}
    return f"""# {TITLE}

{LEAD} Do not trust a value because it appears here: recompute it from the sources named in each claim.

Start with /page.md: the whole specification in one Markdown file, with the evidence and the check for every
claim, each flow step by step, the repository list and, when available, the current accepted
releases and live comparison.

## Files

- /page.md: everything below in one file.
- /claims.json: {len(claims['claims'])} claims ({', '.join(f'{count} {level}' for level, count in counts.items())}).
  Each has `id`, `level`, `claim`, `evidence`, `check` and `limits`.
- /repos.json: every repository involved, and whether its code can reach protected data (`tcb`).
- /releases.json: per workload, the accepted releases and the compose hash of each app in them.
- /live.json: the last comparison of what the gateway verified with the accepted releases.
- /tasks/<workload>.md: one check to carry out, per tracked workload.
- /repo-releases.json: the releases of each repository, and every public repository of the organisations.
- /revisions.json: every revision of the specification; /r/<revision>/page.md is the page as it was.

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


def state_markdown(release_document, live_result):
    """The current accepted releases and live comparison, for page.md."""
    parts = []
    if release_document:
        lines = ["## Accepted releases", ""]
        for name, workload in release_document["workloads"].items():
            lines.append(f"- `{name}` (accepted list sequence {workload['accepted_sequence']}), serving "
                         + ", ".join(f"`{model}`" for model in workload["models"]))
            for entry in workload["accepted"]:
                lines.append(f"  - `{entry['release']}`: " + ", ".join(f"app `{app['app_id']}` `{app['compose_hash']}`" for app in entry["apps"]))
        parts.append("\n".join(lines))
    if live_result:
        lines = [f"## Live comparison", "", f"Observed {live_result['observed_at']} at {live_result['gateway']}/v1/aci/sessions. "
                 "Fetch that URL yourself for the current list.", ""]
        lines += [f"- `{status}`: {text}" for status, text in STATUS_TEXT.items()]
        lines += ["", "| Endpoint | Model | Status | Release | Compose hash |", "| --- | --- | --- | --- | --- |"]
        lines += [f"| {row['endpoint']} | {row['model'] or ''} | {row['status']} | {row['release'] or ''} | `{row['compose_hash'] or ''}` |"
                  for row in live_result["sessions"]]
        parts.append("\n".join(lines))
    return parts


def page_markdown(files, revision=None, release_document=None, live_result=None, repo_releases=None):
    """The whole page as one Markdown document, in the order an agent needs it."""
    head = [f"# {TITLE}"]
    if revision:
        head.append(f"Revision `{revision['revision']}` — {date(revision['at'])}")
    head += [LEAD, "## About\n\n" + ABOUT]
    state = state_markdown(release_document, live_result)
    if state:
        head += ["*What follows is the state when this page was built. Fetch it again yourself.*"] + state
    if release_document:
        tasks = [task_markdown(chain, (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)).replace("\n# ", "\n### ").replace("# ", "### ", 1).strip()
                 for chain in chains(release_document, live_result)]
        if tasks:
            head.append("## Checks, one per tracked workload\n\n" + "\n\n".join(tasks))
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
                      "<p>Serves " + ", ".join(f"<code>{html.escape(model)}</code>" for model in workload["models"]) + ".</p>"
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
.runhead,.run>summary{display:grid;grid-template-columns:minmax(220px,2fr) minmax(105px,.75fr) minmax(185px,1.05fr) minmax(250px,1.55fr);gap:8px 18px;align-items:center;padding:14px 20px}
.runhead{font-size:11.5px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);background:var(--band);border-bottom:1px solid var(--line)}
.run{border-top:1px solid var(--line)}.runhead+.run{border-top:0}.run>summary{list-style:none;cursor:pointer;color:var(--fg);font-size:14px;transition:background .12s}
.run>summary::-webkit-details-marker{display:none}.run>summary:hover{background:color-mix(in srgb,var(--band) 70%,transparent)}
.run-title{display:flex;align-items:flex-start;gap:8px;min-width:0}
.run-title::before{content:"▸";flex:0 0 auto;width:14px;color:var(--muted);margin-top:1px;transition:transform .15s}.run[open]>summary .run-title::before{transform:rotate(90deg)}
.run-title b{display:block;font-size:14.5px;overflow-wrap:anywhere}.run-sub{display:block;font-size:12.5px;color:var(--muted);font-weight:400;margin-top:2px;overflow-wrap:anywhere}
.observed{color:var(--muted);font-size:13px;margin:6px 0 0}.observed .late{display:none}.observed.stale{color:var(--warn)}.observed.stale .late{display:inline}.run>summary .rel .ago{display:block;font-size:12px;margin-top:2px}.run>summary .status{justify-self:start}.run>summary .rel{color:var(--muted);overflow-wrap:anywhere}.run .inside{padding:8px 22px 20px 42px;border-top:1px solid var(--line);background:color-mix(in srgb,var(--band) 35%,var(--card))}
.models-wrap{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 4px}.models-wrap code{font-size:12px;padding:2px 7px}
.domains-list{margin-top:4px}.domains-list summary{font-size:12px;color:var(--muted)}.domains-list div{display:flex;flex-wrap:wrap;gap:4px 8px;margin-top:4px;font-size:12px}
@media(max-width:780px){.runhead{display:none}.run>summary{grid-template-columns:1fr}.run .inside{padding:8px 16px 18px}}
.untracked-card{padding:0;overflow:hidden}.untracked-card>details>summary{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 16px;padding:14px 20px;list-style:none;cursor:pointer;color:var(--fg);font-size:14px}
.untracked-card>details>summary::-webkit-details-marker{display:none}.untracked-card>details>summary:hover{background:color-mix(in srgb,var(--band) 70%,transparent)}
.untracked-card .ut-left{display:flex;flex-wrap:wrap;align-items:center;gap:10px}.untracked-card .ut-right{font-size:13px;color:var(--info);white-space:nowrap}
.untracked-card .ut-body{padding:0 20px 16px;border-top:1px solid var(--line)}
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
.cryptographic,.accepted{color:var(--ok)}.source{color:var(--info)}.declared,.untracked{color:var(--warn)}.not-accepted,.unknown{color:var(--bad)}.absent{color:var(--muted)}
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
  document.querySelectorAll("button[data-copy]").forEach(function (button) {
    var label = button.textContent;
    button.addEventListener("click", function () {
      function say(word) { button.textContent = word; setTimeout(function () { button.textContent = label; }, 1600); }
      navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent)
        .then(function () { say("Copied"); }, function () { say("Copy failed: use the link"); });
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


VERDICT_ONE = {"match": ("accepted", "matches"), "differs": ("unknown", "differs"), "absent": ("absent", "not serving"),
               "unobserved": ("untracked", "not observed")}


def chain_html(chain, gateway, base):
    """One tracked workload: a row that says whether its CVMs run the accepted release, and opens into the evidence."""
    kind, verdict = VERDICT[chain["verdict"]]
    shown = chain["shown"]
    key = chain["workload"]
    code = lambda value: f"<code>{html.escape(value)}</code>"  # noqa: E731
    short = lambda value: f'<code class="hash" title="{html.escape(value)}">{html.escape(value[:12])}</code>' if value else "none"  # noqa: E731
    good = sum(app["verdict"] == "match" for app in chain["apps"])
    idle = sum(app["verdict"] == "absent" for app in chain["apps"])
    serving = len(chain["apps"]) - idle
    counted = (f"{good} of {serving} serving" if serving else "none serving") + (f", {idle} not serving" if idle and serving else "")
    steps = []

    def endpoint_cell(app):
        domains = app.get("domains") or [app["domain"]]
        first = html.escape(domains[0])
        if len(domains) == 1:
            return first
        rest = "".join(f"<code>{html.escape(d)}</code>" for d in domains[1:])
        return f'{first}<details class="domains-list"><summary>+{len(domains) - 1} more endpoints</summary><div>{rest}</div></details>'

    def runs_cell(app):
        if not app["running"]:
            return "none"
        return "<br>".join(short(item["compose_hash"]) + (f' {code(item["release"])}' if item["release"] else " not accepted")
                           for item in app["running"])

    rows = "".join(f'<tr><td>{short(app["app_id"])}</td><td>{endpoint_cell(app)}</td><td>{runs_cell(app)}</td>'
                   f'<td>{short(app["expected"])}</td><td><span class="status {VERDICT_ONE[app["verdict"]][0]}">'
                   f'{VERDICT_ONE[app["verdict"]][1]}</span></td></tr>' for app in chain["apps"])
    state = {"match": "ok", "differs": "bad", "absent": "idle", "unobserved": "part"}[chain["verdict"]]
    note = ""
    if idle and serving:
        note += (" An app that is not serving has no session at the gateway, so the gateway forwards nothing to it; "
                 "it says nothing against the ones that serve.")
    elif idle:
        note += " The gateway holds no session with them, so it forwards nothing to them."
    if chain["verdict"] == "differs":
        note += " Until that CVM is redeployed from an accepted release, the steps below describe what it should run, not what it runs."
    if shown and not shown[0]["apps"]:
        note += (" The steps below show the latest accepted release, " if chain["verdict"] == "absent" else
                 " Which release the CVMs run is unknown; the steps below show the latest accepted release, ")
        note += f"{code(shown[0]['release']['release'])}, as declared."
    elif shown and not chain["common"]:
        note += " Each release below holds only for the apps listed with it."
    by_workload = {}
    for model, names in chain.get("served_by", {}).items():
        for name in names:
            by_workload.setdefault(name, []).append(model)
    elsewhere = "; ".join(", ".join(code(model) for model in models) + f" by workload {code(name)}"
                          for name, models in by_workload.items())
    if elsewhere:
        note += f" Served now: {elsewhere}."
    steps.append((state, "Each serving app's CVM runs the compose of an accepted release",
                  (f"{good} of {serving} serving apps do. The gateway verifies each CVM's hardware quote, which carries the "
                   "hash of the compose it runs; the accepted release says which hash it should be." if serving
                   else "No app of this workload is serving.") + note
                  + '<div class="scroll"><table><thead><tr><th>App</th><th>Endpoint</th><th>Runs</th><th>Latest accepted</th><th>Status</th></tr></thead>'
                  f"<tbody>{rows}</tbody></table></div>",
                  f"<code>curl -s --pinnedpubkey sha256//ATTESTED_KEY {html.escape(gateway)}/v1/aci/sessions</code> after verifying the gateway, and "
                  f"<code>python3 tools/render.py hash {html.escape(key)}</code> at the release tag."))
    for item in shown:
        release = item["release"]
        if chain["common"] or not item["apps"]:
            title, whose = "The release is signed and on the accepted list", ""
        else:
            title = f"Release {release['release']} is signed and on the accepted list"
            whose = "The compose hash of app " + ", ".join(short(a) for a in item["apps"]) + " matches this release. "
        steps.append(("ok", title,
                      f'{whose}<a href="{html.escape(release["url"])}">{code(release["release"])}</a>, built from commit '
                      f'{code(release["source_commit"][:12])}. '
                      + (f'Signed {utc_text(release["signed_at"])}, the time its signature entered the public transparency log. '
                         if release.get("signed_at") else "")
                      + f'Accepted list sequence {chain["accepted_sequence"]}. '
                      "Both signatures were verified when this page was built.",
                      "<code>gh attestation verify measurements.json</code> with the release workflow's identity at that tag."))
        rows, attested = [], 0
        for image in release["images"]:
            built = image.get("provenance")
            attested += bool(built)
            source = (f'built by {code(built["repository"])} at {code(built["ref"].removeprefix("refs/tags/"))}, attested' if built
                      else "third party: pinned by digest only")
            rows.append(f'<tr><td>{code(image["repository"] + ":" + image["tag"])}</td><td><code class="hash" title="{html.escape(image["digest"])}">{html.escape(image["digest"][7:19])}</code></td><td>{source}</td></tr>')
        total = len(release["images"])
        steps.append(("ok", "Its images are pinned by digest",
                      f"{attested} of {total} also carry a verified build attestation, which names the source they were built from. "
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
    if not shown:
        steps.append(("bad", "No release is accepted for this workload", "Its accepted list is empty.", ""))

    items = "".join(f'<li class="{state}"><h4>{html.escape(title)}</h4><p>{text}</p>' + (f'<p class="how">Check: {how}</p>' if how else "") + "</li>"
                    for state, title, text, how in steps)
    task = html.escape(task_markdown(chain, gateway), quote=False)
    if chain["common"]:
        tag = code(chain["common"]["release"])
    elif shown and shown[0]["apps"]:
        tag = " ".join(code(item["release"]["release"]) for item in shown)
    else:
        tag = code(shown[0]["release"]["release"]) if shown else "none accepted"
    signed = ago(shown[0]["release"]["signed_at"]) if len(shown) == 1 and shown[0]["release"].get("signed_at") else ""
    models = chain["models"]
    if len(models) == 1:
        headline = f'<span class="run-title"><span><b>{html.escape(models[0])}</b><span class="run-sub">workload {html.escape(key)}</span></span></span>'
        models_block = ""
    else:
        headline = (f'<span class="run-title"><span><b>{html.escape(key)}</b>'
                    f'<span class="run-sub">{html.escape(models[0])} +{len(models) - 1} more models</span></span></span>')
        models_block = '<div class="models-wrap">' + "".join(code(model) for model in models) + "</div>"
    return (f'<details class="run" id="run-{html.escape(key)}"><summary>'
            f'{headline}<span>{counted}</span>'
            f'<span class="status {kind}">{verdict}</span><span class="rel">{tag}{signed}</span></summary>'
            f'<div class="inside">{models_block}<ol class="chain">{items}</ol><p><button type="button" data-copy="task-{html.escape(key)}">'
            f'Copy this check for your agent</button> <a href="{base}tasks/{html.escape(key)}.md">tasks/{html.escape(key)}.md</a></p>'
            f'<script type="text/plain" id="task-{html.escape(key)}">{task}</script></div></details>')


def running_html(release_document, live_result, base):
    """Step "what is running now": one row per tracked workload, then what the gateway serves that is not tracked yet."""
    gateway = (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)
    found = chains(release_document, live_result)
    parts = []
    if found:
        good = sum(chain["verdict"] == "match" for chain in found)
        idle = sum(chain["verdict"] == "absent" for chain in found)
        summary = f"{good} of {len(found) - idle} serving workloads run an accepted release on every serving CVM"
        if idle:
            summary += f"; {idle} {'is' if idle == 1 else 'are'} not serving"
        rows = "".join(chain_html(chain, gateway, base) for chain in found)
        parts.append(f'<div class="card runs"><div class="runhead"><span>Workload / Model</span><span>Apps</span>'
                     f'<span>Status</span><span>Accepted release</span></div>{rows}</div>'
                     f'<p class="note">{summary}. Open a row for its evidence.</p>')
    else:
        parts.append('<div class="card"><p class="note">No release data is included in this build.</p></div>')
    if live_result:
        others = [row for row in live_result["sessions"] if row["status"] == "untracked"]
        if others:
            rows = "".join(f'<tr><td>{html.escape(row["endpoint"])}</td><td>{html.escape(row["model"] or "")}</td>'
                           f'<td><code title="{html.escape(row["compose_hash"] or "")}">{html.escape((row["compose_hash"] or "")[:12])}</code></td></tr>'
                           for row in others)
            parts.append(f'<div class="card untracked-card"><details><summary>'
                         f'<span class="ut-left"><span class="status untracked">not tracked yet</span>'
                         f'<span>{len(others)} verified gateway sessions have no release in confidential-models yet</span></span>'
                         f'<span class="ut-right">View {len(others)} sessions ▸</span></summary>'
                         f'<div class="ut-body"><p class="note">Their hardware quote is verified by the gateway, but there is no public source to tie the compose hash to yet. Observed {html.escape(live_result["observed_at"])}.</p>'
                         f'<div class="scroll"><table><thead><tr><th>Endpoint</th>'
                         f'<th>Model</th><th>Compose hash</th></tr></thead><tbody>{rows}</tbody></table></div></div></details></div>')
    return "".join(parts), found


def page(files, revision, revisions, base="", release_document=None, live_result=None, repo_pages=False, repo_releases=None):
    """One revision of the specification as a page. `base` is the path back to the site root."""
    claims = json.loads(files["claims.json"])
    repos = json.loads(files["repos.json"])
    latest = not revisions or revision is None or revision["revision"] == revisions[0]["revision"]
    sheets = []

    def repo_href(name):
        return f'{base}repo/{repo_slug(name)}.html' if repo_pages else None

    # 1. what is running now
    running, found = running_html(release_document, live_result, base) if latest else ("", [])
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
                             repo_releases if latest else None)
    observed = ""
    if latest and live_result and live_result.get("observed_at"):
        at = live_result["observed_at"]
        observed = (f'<p class="observed">The gateway was read {ago(at, stale=7200)}<time datetime="{html.escape(at)}">{utc_text(at)}</time>.'
                    '<span class="late"> That is more than two hours ago: the hourly refresh has not run, so this may be out of date.</span></p>')
    step_running = (f'<div class="step" id="running"><div><h2>What is running now</h2><p>Whether each model runs '
                    'what Phala accepted. Open a row for the evidence, down to the source of its images, and a check to hand to your agent.</p>'
                    f'{observed}</div></div>'
                    f"{running}") if latest else ""
    nav_links = (('<a href="#running">Running now</a>' if latest else '')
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
paste it into your own AI agent. It gets every claim with its evidence and the steps to check it, the releases Phala
has accepted, and what the gateway reports right now. Ask it to run the checks and tell you what passed.</p>
<div class="acts"><button class="primary" type="button" data-copy="page-md">Copy page as Markdown</button>
<a href="page.md">or fetch <code>page.md</code></a></div>
<p class="note">It will verify the gateway, read what the gateway has verified, check the signatures of the releases and recompute
their hashes from source, and report the claims that rest on Phala's word as not checked.</p>
<noscript><p>The copy buttons need a script. Without it, use <a href="page.md">page.md</a>.</p></noscript></section>

{step_running}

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


def build(out, models=None, live_path=None, revisions=None, root=ROOT, repo_releases_path=None):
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
    if repo_releases:
        public = {repo["repository"].lower() for found in repo_releases["inventory"].values() for repo in found}
        missing = [repo["repository"] for repo in repos["repos"] if repo["source"] == "public" and repo["repository"].lower() not in public]
        if missing:
            raise SystemExit("repos.json names repositories that are not public in its organisations: " + ", ".join(missing))

    shown = revisions if current else [None] + revisions  # an uncommitted tree is listed before the history
    (out / "index.html").write_text(page(files, current, revisions, "", release_document, live_result, repo_pages=True,
                                         repo_releases=repo_releases))
    (out / "page.md").write_text(page_markdown(files, current, release_document, live_result, repo_releases))
    for revision in shown[1:]:
        directory = out / "r" / revision["revision"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(page(revision["files"], revision, revisions, "../../"))
        (directory / "page.md").write_text(page_markdown(revision["files"], revision))
    (out / "tasks").mkdir(exist_ok=True)
    for chain in chains(release_document, live_result):
        (out / "tasks" / f"{chain['workload']}.md").write_text(
            task_markdown(chain, (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)))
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
    return sorted(path.name for path in out.iterdir())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--models", type=Path, help="clone of confidential-models, with tags")
    parser.add_argument("--live", type=Path, help="a live.json written by live.py")
    parser.add_argument("--repo-releases", type=Path, help="a repo-releases.json written by repo_releases.py")
    args = parser.parse_args(argv)
    print(" ".join(build(args.out, args.models, args.live, repo_releases_path=args.repo_releases)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
