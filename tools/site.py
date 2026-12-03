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
           "absent": ("unknown", "no session at the gateway"), "unobserved": ("untracked", "not observed in this build")}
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
                                 "--deny-self-hosted-runners"], capture_output=True)
        if result.returncode:
            raise SystemExit(f"{tag}: measurements.json carries no valid signature by {signer}")
        return json.loads(path.read_text())


def releases(models, measurements=signed_measurements):
    """What releases.json holds, from a clone of confidential-models and the signed assets of its accepted releases."""
    out = {}
    for name, workload in live.load_models(models).items():
        document = json.loads((Path(models) / "workloads" / name / "workload.json").read_text())
        accepted = []
        for tag in workload["accepted"]:
            measured = measurements(tag)
            accepted.append({"release": tag, "url": f"{MODELS_URL}/releases/tag/{tag}", "compose_hashes": workload["releases"][tag],
                             "source_commit": measured["source_commit"], "os": measured["os"], "images": measured["images"],
                             "model_revisions": measured["model_revisions"]})
        out[name] = {
            "models": document["models"],
            "cvms": [{"cvm": cvm["cvm"], "domains": cvm["domains"], "app_id": cvm["app_id"]} for cvm in document["cvms"]],
            "accepted_version": workload["accepted_version"],
            "accepted": accepted,
        }
    return {"schema": "releases/v2", "source": MODELS_URL, "workloads": out}


def chains(release_document, live_result):
    """One entry per tracked workload: its accepted release, and for each of its CVMs what the gateway saw it run.

    A CVM's `verdict` is `match` (it runs an accepted release), `differs` (it runs something else), `absent` (the
    gateway holds no session for it) or `unobserved` (this build has no live data). The workload's verdict is
    `match` only when every CVM's is; otherwise it is the worst of them.
    """
    out = []
    sessions = (live_result or {}).get("sessions", [])
    for name, workload in (release_document or {"workloads": {}})["workloads"].items():
        release = workload["accepted"][-1] if workload["accepted"] else None
        cvms = []
        for cvm in workload["cvms"]:
            seen = [row for row in sessions if row["endpoint"] in cvm["domains"]]
            running = seen[0]["compose_hash"] if seen else None
            matched = next((entry for entry in workload["accepted"] if entry["compose_hashes"].get(cvm["cvm"]) == running), None)
            verdict = "unobserved" if not live_result else "absent" if not seen else "match" if matched else "differs"
            cvms.append({"cvm": cvm["cvm"], "domain": cvm["domains"][0], "running": running, "verdict": verdict,
                         "expected": (matched or release or {"compose_hashes": {}})["compose_hashes"].get(cvm["cvm"]),
                         "release": (matched or release or {}).get("release")})
        verdict = next((kind for kind in ("differs", "absent", "unobserved") if any(c["verdict"] == kind for c in cvms)), "match")
        out.append({"workload": name, "models": workload["models"], "cvms": cvms, "verdict": verdict,
                    "accepted_version": workload["accepted_version"], "release": release})
    return out


def task_markdown(chain, gateway):
    """A task an agent can carry out to check one workload, with nothing taken from this site on trust."""
    name = chain["workload"]
    repository = MODELS_URL.removeprefix("https://github.com/")
    release = chain["release"]
    endpoints = ", ".join(f"`{cvm['domain']}` (CVM `{cvm['cvm']}`)" for cvm in chain["cvms"])
    lines = [f"# Check `{name}` on Phala confidential inference", "",
             f"Find out whether the confidential VMs that serve {', '.join(f'`{model}`' for model in chain['models'])} "
             f"run a release Phala has accepted. Their endpoints: {endpoints}. Report every step as passed, failed or not checked, "
             "with the values you observed. Recompute every value yourself: nothing below is evidence.", "",
             "1. Verify the gateway. Fetch `" + gateway + "/v1/aci/attestation?nonce=<fresh>`, verify the TDX quote and its "
             f"collateral, and check that the TLS key you connected to is the one the report binds. The claims `gateway/*` in {SELF_URL} "
             "(specification/claims.json) list the full steps.",
             f"2. Read what the gateway verified: `curl -s {gateway}/v1/aci/sessions`. For each endpoint above, find the session "
             "whose `endpoint` it is and note its `compose_hash`.",
             f"3. Get the accepted list: `workloads/{name}/accepted-releases.json` on the default branch of {MODELS_URL}. Verify it: "
             f"`gh attestation verify accepted-releases.json -R {repository} --cert-identity "
             f"{MODELS_URL}/.github/workflows/accepted-releases.yml@refs/heads/main --deny-self-hosted-runners`."]
    if release:
        tag = release["release"]
        lines += [f"4. For each release in that list (when this was written: `{tag}`), download its assets with "
                  f"`gh release download {tag} -R {repository}` and verify `measurements.json`: `gh attestation verify "
                  f"measurements.json -R {repository} --cert-identity {MODELS_URL}/.github/workflows/release-publish.yml@refs/tags/{tag} "
                  "--deny-self-hosted-runners`.",
                  f"5. Recompute the compose hashes from source: check out the tag and run `python3 tools/render.py hash {name}`. Each "
                  "must equal that CVM's `compose_hash` in `measurements.json`, and `sha256sum app-compose.<cvm>.json` of the release asset.",
                  "6. Compare each CVM's hash with the one from step 2. Equal means that CVM runs the accepted release.",
                  "7. For every image in `measurements.json` that has a `provenance`, verify its build: `gh attestation verify "
                  "oci://<repository>@<digest> -R <provenance.repository> --deny-self-hosted-runners`. An image without one is pinned "
                  "by digest only; report it as such."]
    else:
        lines.append("4. The list held no release when this was written. If it still holds none, report that nothing is accepted.")
    lines += ["", "When this was written:"]
    for cvm in chain["cvms"]:
        seen = {"match": f"the gateway reported `{cvm['running']}`, which the accepted release renders",
                "differs": f"the gateway reported `{cvm['running']}`, which no accepted release renders (expected `{cvm['expected']}`)",
                "absent": "the gateway held no session for it", "unobserved": "no live observation was available"}[cvm["verdict"]]
        lines.append(f"- CVM `{cvm['cvm']}`: {seen}.")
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
- /releases.json: per workload, the accepted releases and the compose hash of each CVM in them.
- /live.json: the last comparison of what the gateway verified with the accepted releases.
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


FIRST_REVISION = "bc2c34eaae08"  # the history shown starts here; the draft before it is not republished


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
        if commit.startswith(first):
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
            lines.append(f"- `{name}` (accepted list version {workload['accepted_version']}), serving "
                         + ", ".join(f"`{model}`" for model in workload["models"]))
            for entry in workload["accepted"]:
                lines.append(f"  - `{entry['release']}`: " + ", ".join(f"{cvm} `{digest}`" for cvm, digest in entry["compose_hashes"].items()))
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
            + "".join(f"<li>{html.escape(cvm)}: <code>{digest}</code></li>" for cvm, digest in entry["compose_hashes"].items())
            + "</ul></li>" for entry in workload["accepted"]) or "<li>none</li>"
        blocks.append(f'<article class="workload"><header><code>{html.escape(name)}</code>'
                      f'<span>accepted list version {workload["accepted_version"]}</span></header>'
                      "<p>Serves " + ", ".join(f"<code>{html.escape(model)}</code>" for model in workload["models"]) + ".</p>"
                      f"<h4>Accepted releases</h4><ul>{accepted}</ul></article>")
    return "".join(blocks)


CSS = """
:root{--bg:#f7f8f3;--fg:#101310;--muted:#5c6059;--line:#d8d6cc;--card:#fbfcf8;--band:#eef0e7;--lime:#c5ff2e;--ok:#5f8700;--bad:#c81e1e;--warn:#946200;--info:#4a5fb5;
--head:"ABCArizonaFlare",Georgia,"Times New Roman",serif;--body:"ABCDiatype",system-ui,-apple-system,"Segoe UI",Arial,sans-serif}
@media(prefers-color-scheme:dark){:root{--bg:#070908;--fg:#f7f8f3;--muted:#a0a59b;--line:#262b25;--card:#101310;--band:#161a16;--ok:#c5ff2e;--bad:#ff7a70;--warn:#f0c24b;--info:#aabbff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 var(--body)}h1,h2,.brand{font-family:var(--head);font-weight:500;letter-spacing:-.01em}
a{color:var(--info)}code{font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;overflow-wrap:anywhere}p{margin:8px 0}
.bar{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:12px 28px;background:var(--card);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:12px;color:var(--fg);text-decoration:none}.brand svg{display:block}.brand span{font-family:var(--body);color:var(--muted);font-size:14px;padding-left:12px;border-left:1px solid var(--line)}
main{max-width:1240px;margin:0 auto;padding:32px 28px 80px}main.narrow{max-width:860px}
button{font:inherit;font-size:14px;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:4px;padding:7px 14px;cursor:pointer;white-space:nowrap}
button:hover{border-color:var(--muted)}
.titlerow{display:flex;flex-wrap:wrap;gap:12px 24px;align-items:center}h1{font-size:24px;line-height:1.2;margin:0}
.lead{color:var(--muted);max-width:720px;margin:10px 0 0}.past{border:1px solid var(--warn);border-radius:4px;padding:10px 14px;margin:16px 0 0;background:var(--card)}
.sec{margin:28px 0 0}.sec>header{background:var(--band);border:1px solid var(--line);padding:16px;display:flex;flex-wrap:wrap;gap:4px 16px;align-items:baseline}
.sec>header h2{font-size:17px;margin:0}.sec>header p{margin:0;color:var(--muted);font-size:14px;flex-basis:100%}
.sec>.body{background:var(--card);border:1px solid var(--line);border-top:0;margin:0 12px;padding:4px 0}.sec>.body.pad{padding:16px 20px}
.row{display:grid;grid-template-columns:minmax(180px,300px) 1fr;gap:6px 24px;padding:16px 20px;border-top:1px solid var(--line);text-decoration:none;color:inherit}
.row:first-child{border-top:0}a.row:hover{background:var(--band)}.row h3{font-size:15px;margin:0}.row p{margin:0;color:var(--muted);font-size:14px}
.row .counts{display:block;margin-top:6px;font-size:13px}
@media(max-width:700px){.row{grid-template-columns:1fr}}
.level,.status,.badge{font-size:12px;border:1px solid currentColor;border-radius:999px;padding:1px 9px;white-space:nowrap}
.cryptographic,.accepted{color:var(--ok)}.source{color:var(--info)}.declared,.untracked{color:var(--warn)}.not-accepted,.unknown{color:var(--bad)}
.blurbs{margin:0 0 14px;padding-left:22px;color:var(--muted);font-size:14px}.blurbs b{color:var(--fg)}
.tabs{display:flex;flex-wrap:wrap;gap:0;border-bottom:1px solid var(--line)}.tabs button{border:1px solid transparent;border-bottom:0;border-radius:4px 4px 0 0;background:none;color:var(--muted)}
.tabs button[aria-selected=true]{border-color:var(--line);background:var(--card);color:var(--fg);font-weight:600;margin-bottom:-1px}
.flow{display:none;padding:14px 0 0}.flow.on{display:block}.flow .svg{overflow-x:auto;padding:8px 0}.flow svg{display:block;height:auto;margin:0 auto}
.flow svg text{font:12px var(--body);fill:var(--muted)}.flow svg text.title{font-weight:600;font-size:13px;fill:var(--fg)}
.node rect{fill:var(--card);stroke:var(--fg);stroke-width:1.2}.node.repo rect{stroke:var(--info);fill:color-mix(in srgb,var(--info) 10%,var(--card))}
.node.evidence rect{stroke:var(--warn);fill:color-mix(in srgb,var(--warn) 10%,var(--card))}.node.private rect{stroke:var(--muted);stroke-dasharray:5 4}
.node.party rect{stroke:var(--muted)}.box rect{fill:none;stroke:var(--ok);stroke-width:1.5}.flow svg .box text{fill:var(--ok);font-size:11px;font-weight:600}
.edge path{stroke:var(--fg);stroke-width:1.3}.edge polygon{fill:var(--fg)}.badge circle{fill:var(--fg)}.flow svg .badge text{fill:var(--bg);font-weight:700;font-size:11px}
.steps{margin:10px auto 0;max-width:860px;padding-left:26px}.steps li{margin:5px 0}
.key{display:flex;flex-wrap:wrap;gap:6px 20px;margin:18px 0 0;padding-top:12px;border-top:1px solid var(--line);font-size:13px;color:var(--muted)}
.key span{display:flex;align-items:center;gap:7px}.sw{display:inline-block;width:20px;height:13px;border:1.5px solid var(--fg);border-radius:3px}
.sw-repo{border-color:var(--info);background:color-mix(in srgb,var(--info) 10%,transparent)}.sw-box{border-color:var(--ok)}
.sw-private{border-color:var(--muted);border-style:dashed}.sw-evidence{border-color:var(--warn);background:color-mix(in srgb,var(--warn) 10%,transparent)}
.sw-party{border-color:var(--muted)}.bysubject{font-size:14px;color:var(--muted);margin:12px 0 0}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 0}.chip{border:1px solid var(--line);border-radius:4px;padding:4px 10px;font-size:13px;text-decoration:none;color:var(--fg);background:var(--bg)}
.chip span{color:var(--muted);margin-left:6px}.sub{font-size:13px;color:var(--muted);margin:14px 0 0}
.groups{columns:2 420px;column-gap:16px;padding:16px}.group{break-inside:avoid;border:1px solid var(--line);margin:0 0 16px}
.group>header{background:var(--band);padding:10px 16px;display:flex;gap:10px;align-items:baseline;border-bottom:1px solid var(--line)}.group>header h3{font-size:15px;margin:0}
.group>header span{font-size:13px;color:var(--muted)}.repo{display:block;padding:12px 16px;border-top:1px solid var(--line);text-decoration:none;color:inherit}
.repo:first-of-type{border-top:0}a.repo:hover{background:var(--band)}.repo .top{display:flex;justify-content:space-between;gap:12px;align-items:baseline}
.repo .name{font-weight:600;overflow-wrap:anywhere}.repo .rel{font-size:13px;color:var(--muted);white-space:nowrap}.repo .desc{font-size:13px;color:var(--muted);margin:2px 0 0}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin:6px 0 12px}.tile{border:1px solid var(--line);border-radius:4px;padding:8px 14px;min-width:110px}
.tile b{display:block;font-size:22px;line-height:1.1}.tile span{font-size:13px;color:var(--muted)}
.legend{list-style:none;padding:0;font-size:13px;color:var(--muted);margin:8px 0}.legend .status,.legend .level{margin-right:6px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:var(--muted)}.note{color:var(--muted);font-size:14px}
details>summary{cursor:pointer;font-size:14px;color:var(--info)}pre{background:var(--bg);border:1px solid var(--line);border-radius:4px;padding:12px 14px;overflow-x:auto;font-size:13px}
ul,ol{margin:4px 0;padding-left:22px}li{margin:3px 0}
dialog{border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--fg);padding:0;width:min(900px,94vw);max-height:90vh}
dialog::backdrop{background:rgba(0,0,0,.45)}dialog .head{position:sticky;top:0;display:flex;justify-content:space-between;align-items:center;gap:12px;padding:12px 20px;background:var(--band);border-bottom:1px solid var(--line)}
dialog .head b{font-size:15px}dialog .content{padding:8px 24px 28px}dialog h2{font-size:20px;margin:18px 0 8px}dialog h3{font-size:16px;margin:24px 0 6px}
dialog h4{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:14px 0 4px}.doc h4{font-size:14px;letter-spacing:0;text-transform:none;color:var(--fg)}
.claim{border:1px solid var(--line);border-radius:4px;padding:14px 16px;margin:12px 0;background:var(--bg)}
.claim header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}.claim .id{text-decoration:none;color:inherit}.statement{font-size:16px}
.workload{border:1px solid var(--line);border-radius:4px;padding:12px 16px;margin:10px 0}.workload header{display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between}
.timeline{list-style:none;padding:0;margin:0;border-left:2px solid var(--line)}.timeline li{padding:8px 0 8px 14px;margin:0}
.timeline .now{border-left:2px solid var(--ok);margin-left:-2px}.timeline .meta{color:var(--muted);font-size:13px}
.rels{list-style:none;padding:0;margin:0}.rels li{display:flex;gap:16px;align-items:baseline;padding:9px 20px;border-top:1px solid var(--line);margin:0}.rels li:first-child{border-top:0}
.rels .tag{font-weight:600;min-width:150px}.rels .when{margin-left:auto;color:var(--muted);font-size:13px}
.hero{margin:0 0 4px}.hero h1{font-size:34px}
.agent{margin:24px 0 0;border:2px solid var(--ok);border-radius:6px;background:var(--card);padding:20px 22px}
.agent h2{font-size:18px;margin:0 0 6px}.agent p{margin:6px 0;max-width:820px}.agent .acts{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;margin:14px 0 6px}
button.primary{background:var(--lime);border-color:var(--lime);color:#101310;font-weight:600;padding:9px 18px;font-size:15px}
.agent ol{margin:6px 0 0;color:var(--muted);font-size:14px}
.step{display:flex;gap:14px;align-items:baseline;margin:36px 0 0}.step .n{flex:none;width:30px;height:30px;border-radius:50%;border:1.5px solid var(--fg);display:flex;align-items:center;justify-content:center;font-weight:700}
.step h2{font-size:20px;margin:0}.step p{margin:2px 0 0;color:var(--muted);font-size:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:6px;margin:14px 0 0;padding:16px 20px}
.card.runs{padding:0}.runhead,.run>summary{display:grid;grid-template-columns:minmax(220px,2fr) minmax(150px,1fr) minmax(190px,1fr) minmax(200px,1.4fr);gap:6px 16px;align-items:center;padding:12px 20px}
.runhead{font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:var(--muted);border-bottom:1px solid var(--line)}
.run{border-top:1px solid var(--line)}.runhead+.run{border-top:0}.run>summary{list-style:none;cursor:pointer;color:var(--fg);font-size:14px}
.run>summary::-webkit-details-marker{display:none}.run>summary:hover{background:var(--band)}.run>summary b{font-size:15px;overflow-wrap:anywhere}
.run>summary b::before{content:"▸";display:inline-block;width:16px;color:var(--muted)}.run[open]>summary b::before{content:"▾"}
.run>summary .status{justify-self:start}.run>summary .rel{color:var(--muted);overflow-wrap:anywhere}.run .inside{padding:4px 20px 16px 36px;border-top:1px solid var(--line)}
@media(max-width:760px){.runhead{display:none}.run>summary{grid-template-columns:1fr}}
.chain{list-style:none;margin:16px 0 4px;padding:0}.chain>li{position:relative;margin:0;padding:0 0 18px 30px;border-left:2px solid var(--line);margin-left:9px}
.chain>li:last-child{border-left-color:transparent;padding-bottom:4px}
.chain>li::before{content:"";position:absolute;left:-10px;top:1px;width:14px;height:14px;border-radius:50%;background:var(--card);border:2px solid var(--muted)}
.chain>li.ok::before{border-color:var(--ok);background:var(--ok)}.chain>li.bad::before{border-color:var(--bad);background:var(--bad)}.chain>li.part::before{border-color:var(--warn)}
.chain h4{font-size:15px;margin:0 0 2px;letter-spacing:0;text-transform:none;color:var(--fg)}.chain p{margin:2px 0;font-size:14px}.chain .how{color:var(--muted);font-size:13px}
.chain table{margin-top:6px;font-size:13px}.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;margin:14px 0 0}
.col{background:var(--card);border:1px solid var(--line);border-radius:6px;border-top:4px solid var(--muted);padding:14px 16px}
.col.cryptographic{border-top-color:var(--ok)}.col.source{border-top-color:var(--info)}.col.declared{border-top-color:var(--warn)}
.col.cryptographic,.col.source,.col.declared{color:var(--fg)}.col h3{font-size:15px;margin:2px 0 0;font-weight:500}.col .n{font-size:30px;font-weight:700;line-height:1.1}.card.rows{padding:0}
.col.cryptographic .n{color:var(--ok)}.col.source .n{color:var(--info)}.col.declared .n{color:var(--warn)}.col>p{font-size:13px;color:var(--muted);margin:4px 0 10px}
.col a{display:block;padding:8px 0;border-top:1px solid var(--line);text-decoration:none;color:inherit;font-size:14px}.col a:hover{color:var(--info)}
.col a code.id{display:block;color:var(--muted);font-size:12px}
.ref{margin:48px 0 0;padding-top:20px;border-top:2px solid var(--line)}.ref>h2{font-size:20px;margin:0}.ref>p{color:var(--muted);font-size:14px;margin:2px 0 0}
.changes{list-style:none;padding:0;margin:0}.changes li{display:grid;grid-template-columns:120px 1fr;gap:4px 16px;padding:10px 0;border-top:1px solid var(--line);margin:0}
.changes li:first-child{border-top:0}.changes .when{color:var(--muted);font-size:13px}.changes .meta{color:var(--muted);font-size:13px}
.back{display:inline-block;margin:0 0 14px;text-decoration:none;font-size:14px}footer{margin-top:40px;color:var(--muted);font-size:13px}
"""


SCRIPT = """<script>
(function () {
  document.querySelectorAll("button[data-copy]").forEach(function (button) {
    var label = button.textContent;
    button.addEventListener("click", function () {
      function say(word) { button.textContent = word; setTimeout(function () { button.textContent = label; }, 1600); }
      navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent)
        .then(function () { say("Copied"); }, function () { say("Copy failed: use the link"); });
    });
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


VERDICT_ONE = {"match": ("accepted", "matches"), "differs": ("unknown", "differs"), "absent": ("unknown", "no session"),
               "unobserved": ("untracked", "not observed")}


def chain_html(chain, gateway, base, unfolded=True):
    """One tracked workload: a row that says whether its CVMs run the accepted release, and opens into the evidence."""
    kind, verdict = VERDICT[chain["verdict"]]
    release = chain["release"]
    key = chain["workload"]
    code = lambda value: f"<code>{html.escape(value)}</code>"  # noqa: E731
    short = lambda value: f'<code title="{html.escape(value)}">{html.escape(value[:12])}</code>' if value else "none"  # noqa: E731
    good = sum(cvm["verdict"] == "match" for cvm in chain["cvms"])
    steps = []

    rows = "".join(f'<tr><td>{code(cvm["cvm"])}</td><td>{html.escape(cvm["domain"])}</td><td>{short(cvm["running"])}</td>'
                   f'<td>{short(cvm["expected"])}</td><td><span class="status {VERDICT_ONE[cvm["verdict"]][0]}">'
                   f'{VERDICT_ONE[cvm["verdict"]][1]}</span></td></tr>' for cvm in chain["cvms"])
    state = "ok" if chain["verdict"] == "match" else "part" if chain["verdict"] == "unobserved" else "bad"
    note = "" if chain["verdict"] in ("match", "unobserved") else (
        " Until a CVM is redeployed from an accepted release, the steps below describe what it should run, not what it runs.")
    steps.append((state, "Each CVM runs the compose of the accepted release",
                  f"{good} of {len(chain['cvms'])} do. The gateway verifies each CVM's hardware quote, which carries the hash of the "
                  f"compose it runs; the accepted release says which hash it should be.{note}"
                  '<div class="scroll"><table><thead><tr><th>CVM</th><th>Endpoint</th><th>Runs</th><th>Accepted</th><th></th></tr></thead>'
                  f"<tbody>{rows}</tbody></table></div>",
                  f"<code>curl -s {html.escape(gateway)}/v1/aci/sessions</code> after verifying the gateway, and "
                  f"<code>python3 tools/render.py hash {html.escape(key)}</code> at the release tag."))
    if release:
        steps.append(("ok", "The release is signed and on the accepted list",
                      f'<a href="{html.escape(release["url"])}">{code(release["release"])}</a>, built from commit '
                      f'{code(release["source_commit"][:12])}. Accepted list version {chain["accepted_version"]}. '
                      "Both signatures were verified when this page was built.",
                      "<code>gh attestation verify measurements.json</code> with the release workflow's identity at that tag."))
        rows, attested = [], 0
        for image in release["images"]:
            built = image.get("provenance")
            attested += bool(built)
            source = (f'built by {code(built["repository"])} at {code(built["ref"].removeprefix("refs/tags/"))}, attested' if built
                      else "third party: pinned by digest only")
            rows.append(f"<tr><td>{code(image['repository'] + ':' + image['tag'])}</td><td>{code(image['digest'][7:19])}</td><td>{source}</td></tr>")
        total = len(release["images"])
        steps.append(("ok" if attested == total else "part", "Its images are pinned by digest",
                      f"{attested} of {total} also carry a verified build attestation, which names the source they were built from. "
                      f'The rest are third-party images.<div class="scroll"><table><tbody>{"".join(rows)}</tbody></table></div>',
                      "<code>gh attestation verify oci://&lt;image&gt;@&lt;digest&gt; -R &lt;source repository&gt;</code>"))
        steps.append(("ok", "Model weights and OS image are pinned",
                      "Weights at revision " + ", ".join(code(revision[:12]) for revision in release["model_revisions"])
                      + f"; OS image {code(release['os']['name'])}.", "Both are in the measured compose and in <code>measurements.json</code>."))
    else:
        steps.append(("bad", "No release is accepted for this workload", "Its accepted list is empty.", ""))

    items = "".join(f'<li class="{state}"><h4>{html.escape(title)}</h4><p>{text}</p>' + (f'<p class="how">Check: {how}</p>' if how else "") + "</li>"
                    for state, title, text, how in steps)
    task = html.escape(task_markdown(chain, gateway), quote=False)
    tag = code(release["release"]) if release else "none accepted"
    return (f'<details class="run" id="run-{html.escape(key)}"{" open" if unfolded else ""}><summary>'
            f'<b>{html.escape(", ".join(chain["models"]))}</b><span>{good} of {len(chain["cvms"])} CVMs</span>'
            f'<span class="status {kind}">{verdict}</span><span class="rel">{tag}</span></summary>'
            f'<div class="inside"><ol class="chain">{items}</ol><p><button type="button" data-copy="task-{html.escape(key)}">'
            f'Copy this check for your agent</button> <a href="{base}tasks/{html.escape(key)}.md">tasks/{html.escape(key)}.md</a></p>'
            f'<script type="text/plain" id="task-{html.escape(key)}">{task}</script></div></details>')


def running_html(release_document, live_result, base):
    """Step "what is running now": one row per tracked workload, then what the gateway serves that is not tracked yet."""
    gateway = (live_result or {}).get("gateway", live.DEFAULT_GATEWAY)
    found = chains(release_document, live_result)
    parts = []
    if found:
        good = sum(chain["verdict"] == "match" for chain in found)
        rows = "".join(chain_html(chain, gateway, base, unfolded=len(found) == 1) for chain in found)
        parts.append(f'<div class="card runs"><div class="runhead"><span>Model</span><span>CVMs on the accepted release</span>'
                     f'<span>Status</span><span>Accepted release</span></div>{rows}</div>'
                     f'<p class="note">{good} of {len(found)} tracked models run an accepted release on every CVM. Open a row for its evidence.</p>')
    else:
        parts.append('<div class="card"><p class="note">No release data is included in this build.</p></div>')
    if live_result:
        others = [row for row in live_result["sessions"] if row["status"] == "untracked"]
        if others:
            rows = "".join(f'<tr><td>{html.escape(row["endpoint"])}</td><td>{html.escape(row["model"] or "")}</td>'
                           f'<td><code title="{html.escape(row["compose_hash"] or "")}">{html.escape((row["compose_hash"] or "")[:12])}</code></td></tr>'
                           for row in others)
            parts.append(f'<div class="card"><p><span class="status untracked">not tracked yet</span> The gateway has verified '
                         f'{len(others)} more sessions whose workloads have no release in confidential-models yet. Their hardware '
                         'quote is verified, but there is no public source to tie the compose hash to.</p>'
                         f'<details><summary>The {len(others)} sessions</summary><div class="scroll"><table><thead><tr><th>Endpoint</th>'
                         f'<th>Model</th><th>Compose hash</th></tr></thead><tbody>{rows}</tbody></table></div></details>'
                         f'<p class="note">Observed {html.escape(live_result["observed_at"])}.</p></div>')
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
                            f'<h2>{html.escape(info["title"])}</h2><p>{rich(info["intro"])}</p><ul class="legend">{legend}</ul>'
                            + "".join(claim_html(c) for c in mine)))
        subjects.append(f'<a class="row" href="#contract-{subject}"><h3>{html.escape(info["title"])}</h3>'
                        f'<p>{rich_plain(first_sentence(info["intro"]))}<span class="counts">{counts}</span></p></a>')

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
        background.append(f'<a class="row" href="#doc-{stem}"><h3>{html.escape(title)}</h3><p>{unlinked(summary(text))}</p></a>')

    # reference: repositories
    groups = {}
    for repo in repos["repos"]:
        groups.setdefault(repo.get("group", "Repositories"), []).append(repo)
    group_cards = []
    for title, members in groups.items():
        rows = []
        for repo in members:
            release = latest_release(repo["repository"], repo_releases)
            inner = (f'<div class="top"><span class="name">{html.escape(repo["repository"])}</span>'
                     f'<span class="rel">{release_text(release) if release else ("not public" if repo["source"] != "public" else "")}</span></div>'
                     f'<p class="desc">{rich_plain(repo["role"])}</p>')
            rows.append(f'<a class="repo" href="{repo_href(repo["repository"])}">{inner}</a>' if repo_pages else f'<div class="repo">{inner}</div>')
        group_cards.append(f'<div class="group"><header><h3>{html.escape(title)}</h3><span>{len(members)} '
                           f'{"repository" if len(members) == 1 else "repositories"}</span></header>{"".join(rows)}</div>')
    in_tcb = sum(repo["tcb"] for repo in repos["repos"])
    everything = inventory_html(repos, repo_releases, repo_href if repo_pages else None)

    files_for_programs = [("page.md", "this page as one Markdown file"), (f"{base}llms.txt", "where a program should start"),
                          (f"{base}claims.json", "every claim with its evidence and check"),
                          (f"{base}releases.json", "accepted releases, their compose hashes and images"),
                          (f"{base}live.json", "the last live comparison"), (f"{base}repos.json", "the repositories involved"),
                          (f"{base}repo-releases.json", "the releases of each repository"),
                          (f"{base}revisions.json", "every revision of this specification")]
    file_list = "".join(f'<li><a href="{href}"><code>/{href.removeprefix(base)}</code></a> {text}</li>' for href, text in files_for_programs)

    if revision:
        chip = f'{"Revision" if latest else "Past revision"} {revision["revision"]} · {date(revision["at"])}'
    else:
        chip = "Uncommitted changes"
    past = "" if latest else (f'<div class="past">You are reading a past revision ({date(revision["at"])}). What is running now is on the '
                              f'<a href="{base}">latest revision</a>.</div>')
    markdown = page_markdown(files, revision, release_document if latest else None, live_result if latest else None,
                             repo_releases if latest else None)
    steps = "".join(f"<li>{md.inline(step)}</li>" for step in AGENT_STEPS)
    step_running = (f'<div class="step" id="running"><span class="n">1</span><div><h2>What is running now</h2><p>Whether each model runs '
                    'what Phala accepted. Open a row for the evidence, down to the source of its images, and a check to hand to your agent.</p></div></div>'
                    f"{running}") if latest else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(TITLE)}</title><style>{CSS}</style></head>
<body>
<div class="bar"><a class="brand" href="{base or './'}">{LOGO}<span>Confidential inference</span></a>
<a href="#changes"><button type="button">{html.escape(chip)}</button></a></div>
<main>
<div class="hero"><h1>{html.escape(TITLE)}</h1><p class="lead">{html.escape(LEAD)}</p></div>
{past}

<section class="agent" id="agent"><h2>Start here: give this page to your agent</h2>
<p>You should not have to trust a web page, and you should not have to do the cryptography by hand. Copy this page and
paste it into your own AI agent. It gets every claim with its evidence and the steps to check it, the releases Phala
has accepted, and what the gateway reports right now. Ask it to run the checks and tell you what passed.</p>
<div class="acts"><button class="primary" type="button" data-copy="page-md">Copy page as Markdown</button>
<a href="page.md">or fetch <code>page.md</code></a></div>
<p class="note">What it will do:</p><ol>{steps}</ol>
<noscript><p>The copy buttons need a script. Without it, use <a href="page.md">page.md</a>.</p></noscript></section>

{step_running}

<div class="step" id="claims"><span class="n">{2 if latest else 1}</span><div><h2>What you can check, and what you must take on trust</h2>
<p>{len(claims["claims"])} claims. Each says how far it can be checked; open a subject to read them with their evidence and steps.</p></div></div>
<div class="cols">{tiles}</div>
<div class="card rows">{"".join(subjects)}</div>

<div class="step" id="changes"><span class="n">{3 if latest else 2}</span><div><h2>What changed, and when</h2>
<p>Every change to the claims, repositories or text is a revision. Each can be read as it was.</p></div></div>
<div class="card">{changes_html(revisions, revision, base)}</div>

<div class="ref" id="reference"><h2>Reference</h2><p>Background for the three steps above.</p></div>

{flows_html}

<section class="sec" id="background"><header><h2>Background reading</h2></header><div class="body">{"".join(background)}</div></section>

<section class="sec" id="repos"><header><h2>Repositories</h2><p>{in_tcb} public repositories are in the trusted base:
their code runs where it can reach protected data, so a release of one can change what is true of the service.</p></header>
<div class="groups">{"".join(group_cards)}</div>{everything}</section>

<section class="sec" id="programs"><header><h2>Files for programs</h2></header><div class="body pad"><ul>{file_list}</ul></div></section>

<footer>Built from <a href="{SELF_URL}">{SELF_URL.removeprefix('https://')}</a>. Workload sources and releases:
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
<title>{html.escape(name)} · {TITLE}</title><style>{CSS}</style></head>
<body>
<div class="bar"><a class="brand" href="../">{LOGO}<span>Confidential inference</span></a></div>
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
</main></body></html>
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
