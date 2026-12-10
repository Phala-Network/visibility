#!/usr/bin/env python3
"""Compare what the gateway says it verified with what confidential-models accepts.

    live.py --models PATH [--gateway URL] [--sessions FILE] [--out live.json] [--strict]

GATEWAY, by default DEFAULT_GATEWAY below, is the one place that names the entry the site describes.

The gateway verifies each upstream CVM's TDX quote before forwarding and lists the results at /v1/aci/sessions,
without authentication. For every session of the `phala-direct` verifier this reads the attested compose hash and
looks it up in PATH, a clone of confidential-models with its tags. A session belongs to the app (a dstack app of a
workload, named by its app ID) whose domain its endpoint is:

    accepted       the hash is the app's in a release that the workload's accepted-releases.json lists
    not-accepted   the hash is the app's in a release that the list does not hold (revoked, or not yet accepted)
    unknown        the endpoint is a tracked app's, and no release of its workload renders that hash
    untracked      the endpoint belongs to no workload in confidential-models

It also reads the gateway's model lists and, for every model they give Phala as a provider, asks the gateway which
sessions serve that model ID (/v1/aci/sessions?model=ID). The result lists, per model ID, the Phala sessions the
gateway holds for it, classified the same way; a model with none has no Phala machine serving it now.

Hashes are recomputed from the tagged source with that tag's own renderer, so this does not depend on release
assets. accepted-releases.json must carry the signature that confidential-models' accepted-releases
workflow makes on its default branch (checked with `gh attestation verify`, which needs the GitHub CLI and a
token). The session list is trusted as served: check the
gateway's own attestation first.

Exits 1 on any not-accepted or unknown session, and with --strict on any untracked one. Exits 2 when it cannot
tell, which includes a list whose signature does not verify. Standard library only.
"""
import argparse
import datetime
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

SCHEMA = "live/v1"
VERIFIER = "private-ai-verifier/phala-direct/v1"
PROVIDER = "phala"  # how the gateway's model lists name the provider whose sessions VERIFIER checks
MODEL_LISTS = ("/v1/models", "/v1/embeddings/models")
DEFAULT_GATEWAY = "https://inference.phala.com"
FAILING = ("not-accepted", "unknown")
MODELS_REPOSITORY = "Phala-Network/confidential-models"
ACCEPTED_SIGNER = f"https://github.com/{MODELS_REPOSITORY}/.github/workflows/accepted-releases.yml@refs/heads/main"


class LiveError(Exception):
    pass


def git(models, *args, binary=False):
    result = subprocess.run(["git", "-C", str(models), *args], check=True, capture_output=True)
    return result.stdout if binary else result.stdout.decode()


def rendered_at(models, ref, workload):
    """{app ID: compose hash} of a workload at a ref, computed by that ref's own renderer in a clean export."""
    with tempfile.TemporaryDirectory() as tmp:
        # The whole tools/ directory: the renderer reads its data files (kms.json) next to it.
        archive = git(models, "archive", ref, "tools", f"workloads/{workload}", "pre-launch", binary=True)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(tmp, filter="data")
        spec = importlib.util.spec_from_file_location(f"render_at_{abs(hash((ref, workload)))}", Path(tmp) / "tools" / "render.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _, rendered = module.render(workload, tmp)
        return {app["app_id"]: digest for app, _, _, digest in rendered}


def signed_on_main(path):
    """Raise unless these exact bytes were signed by the accepted-releases workflow on the default branch."""
    result = subprocess.run(["gh", "attestation", "verify", str(path), "-R", MODELS_REPOSITORY,
                             "--cert-identity", ACCEPTED_SIGNER, "--deny-self-hosted-runners"], capture_output=True)
    if result.returncode:
        detail = (result.stderr or result.stdout).decode(errors="replace").strip().splitlines()
        raise LiveError(f"{path}: no valid signature by {ACCEPTED_SIGNER}" + (f" ({detail[-1]})" if detail else ""))


def load_models(models, verify=signed_on_main):
    """Per workload: its apps' domains, its accepted tags, and every release tag's {app ID: compose hash}.

    The accepted tags come from accepted-releases.json at the root of the clone. `verify` is called with that file
    and raises if its signature does not hold. The compose hashes the file states are compared with the ones this
    renders from each tag.
    """
    models = Path(models)
    tags = git(models, "tag", "--list").split()
    listing = models / "accepted-releases.json"
    verify(listing)
    accepted = json.loads(listing.read_text())
    workloads = {}
    for path in sorted((models / "workloads").glob("*/workload.json")):
        name = path.parent.name
        workload = json.loads(path.read_text())
        entry = accepted["workloads"].get(name, {"releases": [], "enforce": False})
        releases = {tag: rendered_at(models, tag, name) for tag in tags if tag.startswith(name + "/")}
        for release in entry["releases"]:
            if release["release"] not in releases:
                raise LiveError(f"{name}: accepted tag {release['release']} does not exist in the clone; fetch tags")
            listed = {app["app_id"]: app["compose_hash"] for app in release["apps"]}
            if listed != releases[release["release"]]:
                raise LiveError(f"{name}: the accepted list states hashes for {release['release']} that its source does not render")
        workloads[name] = {
            "domains": {domain: app["app_id"] for app in workload["apps"] for domain in app["domains"]},
            "accepted": [release["release"] for release in entry["releases"]],
            "accepted_sequence": accepted["sequence"],
            "enforce": entry["enforce"],
            "releases": releases,
        }
    return workloads


def fetch(gateway, path):
    request = urllib.request.Request(gateway.rstrip("/") + path, headers={"User-Agent": "visibility-live/1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def fetch_sessions(gateway):
    return fetch(gateway, "/v1/aci/sessions")


def model_sessions_path(model):
    return "/v1/aci/sessions?model=" + urllib.parse.quote(model, safe="")


def fetch_models(gateway, fetch=fetch):
    """Every model ID the gateway lists with Phala as a provider, sorted, each with the sessions the gateway names for it.

    [{"id", "providers", "document"}]: `document` is the gateway's answer to the per-model session query.
    """
    providers = {}
    for path in MODEL_LISTS:
        for entry in fetch(gateway, path).get("data", []):
            if PROVIDER in (entry.get("providers") or []):
                providers[entry["id"]] = sorted(entry["providers"])
    return [{"id": model, "providers": providers[model], "document": fetch(gateway, model_sessions_path(model))}
            for model in sorted(providers)]


def classify(session, workloads):
    extra = session.get("claims", {}).get("extra", {})
    host = urllib.parse.urlsplit(session.get("endpoint", "")).hostname or ""
    compose_hash = extra.get("compose_hash")
    row = {"endpoint": host, "session_id": session.get("session_id"), "upstream_name": session.get("upstream_name"),
           "model": extra.get("canonical_model_id"),
           "compose_hash": compose_hash, "os_image_hash": extra.get("os_image_hash"),
           "established_at": session.get("established_at"), "expires_at": session.get("expires_at"),
           "workload": None, "app_id": None, "release": None}
    for name, workload in workloads.items():
        if host not in workload["domains"]:
            continue
        app_id = workload["domains"][host]
        row.update(workload=name, app_id=app_id)
        matching = [tag for tag, hashes in workload["releases"].items() if compose_hash and hashes.get(app_id) == compose_hash]
        accepted = [tag for tag in matching if tag in workload["accepted"]]
        if accepted:
            row.update(status="accepted", release=sorted(accepted)[-1])
        elif matching:
            row.update(status="not-accepted", release=sorted(matching)[-1])
        else:
            row["status"] = "unknown"
        return row
    row["status"] = "untracked"
    return row


def classified(document, workloads):
    """The Phala sessions of a session list, classified and in a stable order."""
    sessions = [session for session in document.get("sessions", []) if session.get("verifier_id") == VERIFIER]
    return sorted((classify(session, workloads) for session in sessions),
                  key=lambda row: (row["status"], row["endpoint"], row["upstream_name"] or ""))


def compare(document, workloads, gateway, now=None, models=None):
    """The report. `models` is what fetch_models returned, or None when only a session list is at hand."""
    rows = classified(document, workloads)
    seen = {(row["workload"], row["app_id"]) for row in rows if row["workload"]}
    silent = sorted(f"{name}/{app_id}" for name, workload in workloads.items()
                    for app_id in set(workload["domains"].values()) if (name, app_id) not in seen)
    counts = {status: sum(row["status"] == status for row in rows) for status in ("accepted", "not-accepted", "unknown", "untracked")}
    return {
        "schema": SCHEMA,
        "observed_at": (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gateway": gateway,
        "source": "/v1/aci/sessions as served; the gateway's own attestation is checked separately",
        "workloads": {name: {"accepted": workload["accepted"], "accepted_sequence": workload["accepted_sequence"],
                             "enforce": workload["enforce"]}
                      for name, workload in workloads.items()},
        "counts": counts,
        "no_session": silent,
        "sessions": rows,
        "models": None if models is None else [
            {"id": model["id"], "providers": model["providers"], "sessions": classified(model["document"], workloads)}
            for model in models],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--models", required=True, type=Path, help="clone of confidential-models, with tags")
    parser.add_argument("--gateway", default=DEFAULT_GATEWAY)
    parser.add_argument("--sessions", type=Path, help="read a saved /v1/aci/sessions response instead of fetching")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--strict", action="store_true", help="also fail on untracked endpoints")
    args = parser.parse_args(argv)
    try:
        workloads = load_models(args.models)
        document = json.loads(args.sessions.read_text()) if args.sessions else fetch_sessions(args.gateway)
        models = None if args.sessions else fetch_models(args.gateway)
    except (LiveError, subprocess.CalledProcessError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    result = compare(document, workloads, args.gateway, models=models)
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        args.out.write_text(text)
    else:
        sys.stdout.write(text)
    failing = [row for row in result["sessions"] if row["status"] in FAILING + (("untracked",) if args.strict else ())]
    for row in failing:
        print(f"{row['status']}: {row['endpoint']} runs compose {row['compose_hash']}", file=sys.stderr)
    print(", ".join(f"{count} {status}" for status, count in result["counts"].items()), file=sys.stderr)
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
