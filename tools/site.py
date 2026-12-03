#!/usr/bin/env python3
"""Build the static site: the specification as one document for people, and the same content for programs.

    site.py --out DIR [--models PATH] [--live live.json] [--repo-releases repo-releases.json]

Writes
    DIR/index.html            the current specification as an index: overview documents and contracts (each opens
                              in place), flows, repository releases, and the live comparison and accepted
                              releases when their data is given
    DIR/page.md               the same content as one Markdown file; the page's "Copy page as Markdown" button
                              copies it, so a person can hand it to an agent that checks the claims
    DIR/r/<revision>/         index.html and page.md of every past revision of specification/
    DIR/repo/<name>.html      one page per repository in repos.json, with its releases when given
    DIR/claims.json, repos.json, revisions.json, llms.txt, and releases.json / live.json /
    repo-releases.json when given

A revision is a commit that changed specification/; the history is read from git, so the checkout needs its
full history. Flowcharts are drawn by Graphviz (`dot` must be on PATH). --models is a clone of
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live
import md
import spec

MODELS_URL = "https://github.com/Phala-Network/confidential-models"
SELF_URL = "https://github.com/Phala-Network/visibility"
ROOT = Path(__file__).resolve().parent.parent
TITLE = "Phala confidential inference: claims and how to check them"
LEAD = ("What Phala states about its confidential inference service, the evidence for each statement and the steps "
        "to check it. This site holds no evidence itself: each value can be recomputed from the sources it links.")
ABOUT = """### How to use

Copy this page as Markdown and give it to your own AI agent, or read it yourself. Every contract lists its
evidence and the steps to check it with public data and standard tools.

### Order of work for a check

1. Verify the gateway first (claims `gateway/*`): its quote, its compose, the TLS key it binds.
2. Read what the gateway verified at `/v1/aci/sessions` on the gateway's hostname.
3. For a workload, verify the release signature and the accepted list's signature with `gh attestation verify`,
   then recompute the compose hashes with the renderer at that tag in """ + MODELS_URL + """.
4. Report `declared` claims as not checked. They are listed so that it is clear what rests on trust.

### How it stays current

The specification lives in """ + SELF_URL + """ under `specification/`. Every change to it is a revision;
the timeline on the page lists them all and each can be read as it was."""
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


def releases(models):
    """What releases.json holds, from a clone of confidential-models."""
    out = {}
    for name, workload in live.load_models(models).items():
        document = json.loads((Path(models) / "workloads" / name / "workload.json").read_text())
        out[name] = {
            "models": document["models"],
            "cvms": [{"cvm": cvm["cvm"], "domains": cvm["domains"], "app_id": cvm["app_id"]} for cvm in document["cvms"]],
            "accepted_version": workload["accepted_version"],
            "accepted": [{"release": tag, "url": f"{MODELS_URL}/releases/tag/{tag}", "compose_hashes": workload["releases"][tag]}
                         for tag in workload["accepted"]],
        }
    return {"schema": "releases/v1", "source": MODELS_URL, "workloads": out}


def llms_txt(claims):
    counts = {level: sum(c["level"] == level for c in claims["claims"]) for level in spec.LEVELS}
    return f"""# {TITLE}

{LEAD} Do not trust a value because it appears here: recompute it from the sources named in each claim.

Start with /page.md: the whole specification in one Markdown file, with the evidence and the check for every
claim, the flowcharts as Graphviz source, the repository list and, when available, the current accepted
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


def history(root=ROOT):
    """Every commit that changed specification/, newest first, each with the files as they were.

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
    return out


def documents(files):
    """The prose documents of a snapshot, in reading order: [(path, text)]."""
    first = {"README.md": 0, "concepts.md": 1, "mental-model.md": 1}
    names = [name for name in files if name.endswith(".md") and "/" not in name]
    return [(name, files[name]) for name in sorted(names, key=lambda name: (first.get(name, 2), name))]


def flowcharts(files):
    """[(name, caption, dot source)] of a snapshot. The caption is the file's leading comment."""
    out = []
    for name in sorted(files):
        if name.startswith("flowcharts/") and name.endswith(".dot"):
            caption = re.match(r"\s*//\s*(.+)", files[name])
            out.append((name[len("flowcharts/"):-len(".dot")], caption.group(1).strip() if caption else "", files[name]))
    return out


def render_dot(source):
    """Graphviz source to an inline SVG that follows the page's colours."""
    svg = subprocess.run(["dot", "-Tsvg"], input=source, check=True, capture_output=True, text=True).stdout
    svg = svg[svg.index("<svg"):]
    svg = re.sub(r"<!--.*?-->\s*", "", svg, flags=re.S)
    svg = re.sub(r'<polygon fill="white" stroke="none"[^>]*/>\s*', "", svg, count=1)
    svg = re.sub(r'<svg width="([^"]*)" height="[^"]*"', r'<svg role="img" fill="currentColor" width="100%" style="max-width:\1"', svg, count=1)
    svg = svg.replace('stroke="black"', 'stroke="currentColor"').replace('fill="black"', 'fill="currentColor"')
    return re.sub(r' font-family="[^"]*"', "", svg)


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
    """The whole page as one Markdown document."""
    head = [f"# {TITLE}"]
    if revision:
        head.append(f"Revision `{revision['revision']}` — {date(revision['at'])}")
    head += [LEAD, "## About\n\n" + ABOUT, "*The specification begins here.*"]
    body = [text.strip() for _, text in documents(files)]
    body += [files[name].strip() for name in sorted(files) if name.startswith("contracts/") and name.endswith(".md")]
    body += [f"## `flowcharts/{name}.dot`\n\n```dot\n{source.strip()}\n```" for name, _, source in flowcharts(files)]
    if "repos.json" in files:
        body.append(f"## `repos.json`\n\n```json\n{files['repos.json'].strip()}\n```")
    others = listed_elsewhere(json.loads(files["repos.json"]), repo_releases) if "repos.json" in files else None
    if others is not None:
        lines = ["## Every other public repository", "", "Outside the trusted base: no gateway or workload release pins them.", ""]
        for organisation, found in others.items():
            lines += [f"### {organisation} ({len(found)})", "",
                      ", ".join(f"`{repo['repository'].split('/')[1]}`" + (" (archived)" if repo["archived"] else "") for repo in found), ""]
        body.append("\n".join(lines).strip())
    state = state_markdown(release_document, live_result)
    if state:
        body += ["*The specification ends here. What follows is the state when this page was built.*"] + state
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


def live_html(result):
    if not result:
        return "<p>No live comparison is included in this build.</p>"
    counts = result["counts"]
    tiles = "".join(f'<div class="tile {status}"><b>{counts[status]}</b><span>{status}</span></div>' for status in STATUS_TEXT)
    rows = "".join(
        f'<tr><td>{html.escape(row["endpoint"])}</td><td>{html.escape(row["model"] or "")}</td>'
        f'<td><span class="status {row["status"]}">{row["status"]}</span></td>'
        f'<td>{html.escape(row["release"] or "")}</td><td><code title="{html.escape(row["compose_hash"] or "")}">'
        f'{html.escape((row["compose_hash"] or "")[:12])}</code></td></tr>' for row in result["sessions"])
    silent = ""
    if result["no_session"]:
        silent = ("<p class=\"note\">Tracked CVMs the gateway holds no session for: "
                  + ", ".join(f"<code>{html.escape(name)}</code>" for name in result["no_session"]) + ".</p>")
    legend = "".join(f"<li><span class=\"status {status}\">{status}</span> {text}</li>" for status, text in STATUS_TEXT.items())
    return (f'<p>Observed {html.escape(result["observed_at"])} at <code>{html.escape(result["gateway"])}</code>. '
            "The gateway verifies each upstream CVM before forwarding and lists what it verified. This compares "
            "that list with the accepted releases.</p>"
            f'<div class="tiles">{tiles}</div>{silent}<ul class="legend">{legend}</ul>'
            f'<details><summary>All {len(result["sessions"])} verified sessions</summary>'
            '<div class="scroll"><table><thead><tr><th>Endpoint</th><th>Model</th><th>Status</th><th>Release</th>'
            f"<th>Compose hash</th></tr></thead><tbody>{rows}</tbody></table></div></details>")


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
:root{--bg:#f7f7f5;--fg:#16211f;--muted:#5d6b68;--line:#dfe3e1;--card:#fff;--band:#eef1f0;--ok:#1a7f4b;--bad:#b3261e;--warn:#8a5a00;--info:#2f5d9b}
@media(prefers-color-scheme:dark){:root{--bg:#121514;--fg:#e7ebea;--muted:#96a3a0;--line:#2a302e;--card:#191d1c;--band:#1f2423;--ok:#5cc48d;--bad:#f0857d;--warn:#e0b25a;--info:#8fb2e8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
a{color:var(--info)}code{font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;overflow-wrap:anywhere}p{margin:8px 0}
.bar{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:12px 28px;background:var(--card);border-bottom:1px solid var(--line)}
.brand{font-weight:700;font-size:18px;color:var(--fg);text-decoration:none}.brand span{font-weight:400;color:var(--muted);margin-left:8px;font-size:14px}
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
.flow{display:none}.flow.on{display:block}.flowwrap{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start;padding:16px 0}
.flowwrap .svg{flex:1 1 560px;min-width:0;overflow-x:auto}.flowwrap svg{display:block;height:auto;margin:0 auto}
.key{flex:0 0 220px;border:1px solid var(--line);border-radius:4px;padding:10px 12px;font-size:13px}.key b{display:block;margin-bottom:6px}
.key div{display:flex;align-items:center;gap:8px;margin:4px 0}.sw{width:22px;height:14px;border:1.5px solid var(--fg);border-radius:4px;flex:none}
.sw.repo{border-color:var(--info);background:color-mix(in srgb,var(--info) 12%,transparent)}.sw.cvm{border-color:var(--ok);border-radius:0}
.sw.private{border-color:var(--muted);border-style:dashed}.sw.evidence{border-color:var(--warn);background:color-mix(in srgb,var(--warn) 12%,transparent)}
.sw.input{border-color:var(--muted)}.sw.optional{border:0;border-top:1.5px dashed var(--fg);height:0}
svg text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
.node.repo path{stroke:var(--info);fill:color-mix(in srgb,var(--info) 12%,transparent)}.cluster.cvm polygon{stroke:var(--ok)}
.node.private path{stroke:var(--muted);stroke-dasharray:5 3}.node.evidence path{stroke:var(--warn);fill:color-mix(in srgb,var(--warn) 12%,transparent)}
.node.input path{stroke:var(--muted)}.cluster.group polygon{stroke:var(--line)}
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
.back{display:inline-block;margin:0 0 14px;text-decoration:none;font-size:14px}footer{margin-top:40px;color:var(--muted);font-size:13px}
"""


SCRIPT = """<script>
(function () {
  var copy = document.getElementById("copy");
  copy.addEventListener("click", function () {
    function say(word) { copy.textContent = word; setTimeout(function () { copy.textContent = "Copy page as Markdown"; }, 1600); }
    navigator.clipboard.writeText(document.getElementById("page-md").textContent)
      .then(function () { say("Copied"); }, function () { say("Copy failed: open page.md"); });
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
KEY = [("repo", "Released repository"), ("cvm", "Attested confidential VM"), ("private", "Operated by Phala, not attested"),
       ("evidence", "Release artifact or evidence"), ("step", "Build, release or run step"), ("input", "Outside party"),
       ("optional", "Carries no protected data, or open to anyone")]
DOC_TITLES = {"README.md": "Overview", "concepts.md": "Concepts", "mental-model.md": "Mental model", "data.md": "Data boundaries"}


def spec_link(target):
    """Where a link between specification files points on the page."""
    if target.startswith(("https://", "#")):
        return target
    if target.startswith("contracts/"):
        name = target[len("contracts/"):].removesuffix(".md")
        return f"#contract-{name}" if name else "#contracts"
    if target.startswith("flowcharts"):
        return "#flows"
    return {"claims.json": "#contracts", "repos.json": "#repos"}.get(target, "#doc-" + target.removesuffix(".md"))


def summary(text):
    """The first paragraph of a Markdown document, after its title."""
    for block in re.split(r"\n\s*\n", re.sub(r"<!--.*?-->", "", text, flags=re.S)):
        block = " ".join(block.split())
        if block and not block.startswith(("#", "|", "-", "```")):
            return block
    return ""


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


def timeline_html(revisions, current, base):
    items = []
    for index, revision in enumerate(revisions):
        here = current is not None and revision["revision"] == current["revision"]
        href = base if index == 0 else f'{base}r/{revision["revision"]}/'
        extra = "".join(f" · {html.escape(revision[key])}" for key in ("event", "decision") if revision[key])
        items.append(f'<li class="{"now" if here else ""}"><a href="{href}"><code>{revision["revision"]}</code></a> '
                     f'{html.escape(revision["subject"])}<br><span class="meta">{date(revision["at"])}'
                     f'{" · latest" if index == 0 else ""}{" · shown" if here else ""}{extra} · '
                     f'<a href="{SELF_URL}/commit/{revision["commit"]}">what changed</a></span></li>')
    return f'<ol class="timeline">{"".join(items)}</ol>' if items else "<p>No committed revision yet.</p>"


def page(files, revision, revisions, base="", release_document=None, live_result=None, dot=render_dot, repo_pages=False,
         repo_releases=None):
    """One revision of the specification as a page. `base` is the path back to the site root."""
    claims = json.loads(files["claims.json"])
    repos = json.loads(files["repos.json"])
    latest = not revisions or revision is None or revision["revision"] == revisions[0]["revision"]
    sheets = []

    def repo_href(name):
        return f'{base}repo/{repo_slug(name)}.html' if repo_pages else None

    overview = []
    for name, text in documents(files):
        stem = name.removesuffix(".md")
        title = DOC_TITLES.get(name) or (re.search(r"^#\s+(.+)$", text, re.M) or [None, stem])[1]
        body = md.to_html(re.sub(r"\A\s*#\s+.*\n", f"# {title}\n", text, count=1), spec_link, shift=1)
        if name == "README.md":
            body += f"<h3>About this page</h3>{md.to_html(ABOUT, spec_link, shift=1)}"
        sheets.append(sheet(f"doc-{stem}", title, f'<div class="doc">{body}</div>'))
        overview.append(f'<a class="row" href="#doc-{stem}"><h3>{html.escape(title)}</h3><p>{unlinked(summary(text))}</p></a>')

    contracts = []
    for subject, info in claims["subjects"].items():
        mine = [c for c in claims["claims"] if c["id"].split("/")[0] == subject]
        counts = " ".join(f'<span class="level {level}">{sum(c["level"] == level for c in mine)} {level}</span>'
                          for level in spec.LEVELS if any(c["level"] == level for c in mine))
        legend = "".join(f'<li><span class="level {level}">{level}</span> {html.escape(spec.LEVEL_TEXT[level])}</li>' for level in spec.LEVELS)
        sheets.append(sheet(f"contract-{subject}", info["title"],
                            f'<h2>{html.escape(info["title"])}</h2><p>{rich(info["intro"])}</p><ul class="legend">{legend}</ul>'
                            + "".join(claim_html(c) for c in mine)))
        contracts.append(f'<a class="row" href="#contract-{subject}"><h3>{html.escape(info["title"])}</h3>'
                         f'<p>{rich_plain(info["intro"])}<span class="counts">{counts}</span></p></a>')

    charts = flowcharts(files)
    flows = ""
    if charts:
        blurbs, tabs, panels = [], [], []
        for index, (name, caption, source) in enumerate(charts):
            title, _, text = caption.partition(": ")
            title, text = (title, text) if text else (name.capitalize(), caption)
            blurbs.append(f"<li><b>{html.escape(title)}</b>: {html.escape(text)}</li>")
            tabs.append(f'<button type="button" role="tab" data-flow="flow-{name}" aria-selected="{str(index == 0).lower()}">{html.escape(title)}</button>')
            used = [kind for kind, _ in KEY if f'class="{kind}"' in source]
            key = "".join(f'<div><span class="sw {kind}"></span>{html.escape(text)}</div>' for kind, text in KEY if kind in used)
            chips = []
            for repo in repos["repos"]:
                if mentions(repo["repository"], source):
                    release = latest_release(repo["repository"], repo_releases)
                    inner = html.escape(repo["repository"]) + (f"<span>{html.escape(release['tag'])}</span>" if release else "")
                    chips.append(f'<a class="chip" href="{repo_href(repo["repository"])}">{inner}</a>' if repo_pages
                                 else f'<span class="chip">{inner}</span>')
            panels.append(f'<div class="flow{" on" if index == 0 else ""}" id="flow-{name}" role="tabpanel">'
                          f'<div class="flowwrap"><div class="svg">{dot(source)}</div><div class="key"><b>Key</b>{key}</div></div>'
                          + (f'<p class="sub">Repositories in this flow</p><div class="chips">{"".join(chips)}</div>' if chips else "")
                          + f'<details class="sub"><summary>Graphviz source (<code>flowcharts/{name}.dot</code>)</summary>'
                          f"<pre><code>{html.escape(source, quote=False)}</code></pre></details></div>")
        flows = (f'<section class="sec" id="flows"><header><h2>Flows</h2></header><div class="body pad">'
                 f'<ol class="blurbs">{"".join(blurbs)}</ol><div class="tabs" role="tablist">{"".join(tabs)}</div>{"".join(panels)}</div></section>')

    state = ""
    if latest:
        state = (f'<section class="sec" id="live"><header><h2>Live comparison</h2><p>What the gateway has verified, compared with the '
                 f'accepted releases.</p></header><div class="body pad">{live_html(live_result)}</div></section>'
                 '<section class="sec" id="releases"><header><h2>Accepted releases</h2><p>A release ties a compose hash to public source. '
                 "Each workload's accepted list says which releases stand now. Both are signed by the workflow that wrote them.</p></header>"
                 f'<div class="body pad">{releases_html(release_document)}</div></section>')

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
                          (f"{base}releases.json", "accepted releases and their compose hashes"),
                          (f"{base}live.json", "the last live comparison"), (f"{base}repos.json", "the repositories involved"),
                          (f"{base}repo-releases.json", "the releases of each repository"),
                          (f"{base}revisions.json", "every revision of this specification")]
    file_list = "".join(f'<li><a href="{href}"><code>/{href.removeprefix(base)}</code></a> {text}</li>' for href, text in files_for_programs)

    if revision:
        chip = f'{"Current revision" if latest else "Past revision"} · {revision["revision"]}'
    else:
        chip = "Uncommitted changes"
    past = "" if latest else (f'<div class="past">You are reading a past revision ({date(revision["at"])}). Live data is on the '
                              f'<a href="{base}">latest revision</a>.</div>')
    sheets.append(sheet("timeline", "Revision timeline",
                        "<p class=\"note\">Every commit that changed the specification is a revision. Each can be read as it was.</p>"
                        + timeline_html(revisions, revision, base)))
    markdown = page_markdown(files, revision, release_document if latest else None, live_result if latest else None,
                             repo_releases if latest else None)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{TITLE}</title><style>{CSS}</style></head>
<body>
<div class="bar"><a class="brand" href="{base or './'}">Phala<span>confidential inference</span></a>
<a href="#timeline"><button type="button">{html.escape(chip)}</button></a></div>
<main>
<div class="titlerow"><h1>What Phala claims, and how to check it</h1><button id="copy" type="button">Copy page as Markdown</button></div>
<p class="lead">{html.escape(LEAD)}</p>
<noscript><p class="past">This page opens its documents with a script. Without it, read <a href="page.md">page.md</a>.</p></noscript>
{past}

<section class="sec" id="overview"><header><h2>High-level overview</h2></header><div class="body">{"".join(overview)}</div></section>

<section class="sec" id="contracts"><header><h2>Specific contracts</h2><p>Each contract is a set of statements, each with its
evidence, the steps to check it, and what it does not cover.</p></header><div class="body">{"".join(contracts)}</div></section>

{flows}

{state}

<section class="sec" id="repos"><header><h2>Repository releases</h2><p>{in_tcb} public repositories are in the trusted base:
their code runs where it can reach protected data, so a release of one can change what is true of the service.</p></header>
<div class="groups">{"".join(group_cards)}</div></section>

{everything}

<section class="sec" id="programs"><header><h2>For programs</h2></header><div class="body pad"><ul>{file_list}</ul></div></section>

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
    return (f'<section class="sec" id="inventory"><header><h2>Every public repository</h2><p>The organisations '
            + ", ".join(f"<code>{html.escape(name)}</code>" for name in others)
            + f' have {total} public repositories. {part} are part of the service and are listed above. The other '
            f'{sum(len(found) for found in others.values())} are outside the trusted base: no gateway or workload release pins them. '
            f'They are listed here so that none is left unclassified.</p></header><div class="body pad">{"".join(blocks)}</div></section>')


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
    flows = [(chart, caption) for chart, caption, source in flowcharts(files) if mentions(name, source)]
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
    flow_list = "".join(f'<li><a href="../#flow-{chart}">{html.escape(caption.partition(": ")[0])}</a>: '
                        f'{html.escape(caption.partition(": ")[2])}</li>' for chart, caption in flows)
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
<div class="bar"><a class="brand" href="../">Phala<span>confidential inference</span></a></div>
<main class="narrow">
<a class="back" href="../">&larr; All claims</a>
<h1>{html.escape(name)}</h1>
<p class="lead">{rich(repo["role"])}</p>
<p>{badge} {f'<code>{release_text(release)}</code> · ' if release else ''}{link}</p>
<p class="note">{reach}</p>
{accepted}
<section class="sec"><header><h2>Releases</h2></header><div class="body">{releases_block}</div></section>
<section class="sec"><header><h2>Flows it appears in</h2></header><div class="body pad">{f"<ul>{flow_list}</ul>" if flow_list else '<p class="note">None.</p>'}</div></section>
<section class="sec"><header><h2>Contracts that name it</h2></header><div class="body pad">{f"<ul>{claim_list}</ul>" if claim_list else '<p class="note">None.</p>'}</div></section>
</main></body></html>
"""


def build(out, models=None, live_path=None, revisions=None, dot=render_dot, root=ROOT, repo_releases_path=None):
    """Write the site. `revisions` defaults to the git history of specification/."""
    claims, repos = spec.load()
    found = spec.problems(claims, repos)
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
    (out / "index.html").write_text(page(files, current, revisions, "", release_document, live_result, dot, repo_pages=True,
                                         repo_releases=repo_releases))
    (out / "page.md").write_text(page_markdown(files, current, release_document, live_result, repo_releases))
    for revision in shown[1:]:
        directory = out / "r" / revision["revision"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(page(revision["files"], revision, revisions, "../../", dot=dot))
        (directory / "page.md").write_text(page_markdown(revision["files"], revision))
    (out / "repo").mkdir(exist_ok=True)
    for repo in repos["repos"]:
        (out / "repo" / f"{repo_slug(repo['repository'])}.html").write_text(repo_page(repo, files, release_document, repo_releases))

    (out / "llms.txt").write_text(llms_txt(claims))
    (out / "revisions.json").write_text(json.dumps({"schema": "revisions/v1", "source": SELF_URL, "revisions": [
        {key: revision[key] for key in ("revision", "commit", "at", "subject", "event", "decision")}
        | {"page": "page.md" if index == 0 and current else f"r/{revision['revision']}/page.md"}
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
