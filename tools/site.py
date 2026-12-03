#!/usr/bin/env python3
"""Build the static site: the specification as one document for people, and the same content for programs.

    site.py --out DIR [--models PATH] [--live live.json]

Writes
    DIR/index.html            the current specification: documents, contracts, flowcharts, repositories, and the
                              live comparison and accepted releases when their data is given
    DIR/page.md               the same content as one Markdown file; the page's "Copy page as Markdown" button
                              copies it, so a person can hand it to an agent that checks the claims
    DIR/r/<revision>/         index.html and page.md of every past revision of specification/
    DIR/repo/<name>.html      one page per repository in repos.json
    DIR/claims.json, repos.json, revisions.json, llms.txt, and releases.json / live.json when given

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
    return re.search(r"(?<![\w/-])" + re.escape(repository) + r"(?![\w-])", text) is not None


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


def page_markdown(files, revision=None, release_document=None, live_result=None):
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
            '<div class="scroll"><table><thead><tr><th>Endpoint</th><th>Model</th><th>Status</th><th>Release</th>'
            f"<th>Compose hash</th></tr></thead><tbody>{rows}</tbody></table></div>")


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
:root{--bg:#fbfbfa;--fg:#1c1d1f;--muted:#62666d;--line:#dcdfe3;--card:#fff;--ok:#1a7f4b;--bad:#b3261e;--warn:#8a5a00;--info:#3a5f9a}
@media(prefers-color-scheme:dark){:root{--bg:#131416;--fg:#e8e9eb;--muted:#9a9fa7;--line:#2c2f34;--card:#1a1c1f;--ok:#5cc48d;--bad:#f0857d;--warn:#e0b25a;--info:#8fb2e8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding:40px 20px 80px}h1{font-size:30px;line-height:1.2;margin:0 0 12px}
h2{font-size:21px;margin:56px 0 12px;padding-top:16px;border-top:1px solid var(--line)}h3{font-size:17px;margin:32px 0 8px}
h4{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:16px 0 4px}
p{margin:8px 0}a{color:var(--info)}code{font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;overflow-wrap:anywhere}
.lead{font-size:18px;color:var(--muted);max-width:720px}nav{display:flex;flex-wrap:wrap;gap:6px 18px;margin:20px 0 0;font-size:14px}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px;min-width:120px}
.tile b{display:block;font-size:26px;line-height:1.1}.tile span{font-size:13px;color:var(--muted)}
.claim,.workload,.box{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 18px;margin:12px 0}
.claim header,.workload header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}
.claim .id{text-decoration:none;color:inherit}.statement{font-size:17px}
.level,.status{font-size:12px;border:1px solid currentColor;border-radius:999px;padding:1px 9px;white-space:nowrap}
.cryptographic,.accepted{color:var(--ok)}.source{color:var(--info)}.declared,.untracked{color:var(--warn)}.not-accepted,.unknown{color:var(--bad)}
ul,ol{margin:4px 0;padding-left:22px}li{margin:3px 0}.legend{list-style:none;padding:0;font-size:14px;color:var(--muted)}.legend .status{margin-right:6px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:var(--muted)}.note{color:var(--muted);font-size:14px}footer{margin-top:60px;color:var(--muted);font-size:14px}
.titlerow{display:flex;flex-wrap:wrap;gap:12px 24px;align-items:flex-start;justify-content:space-between}.titlerow h1{flex:1 1 420px}
button{font:inherit;font-size:14px;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 14px;cursor:pointer;white-space:nowrap}
button:hover{border-color:var(--muted)}.rev{font-size:14px;color:var(--muted)}.past{border-color:var(--warn)}
.timeline{font-size:14px}.timeline summary{cursor:pointer;color:var(--info)}.timeline ol{list-style:none;padding:0;margin:10px 0 0;border-left:2px solid var(--line)}
.timeline li{margin:0;padding:6px 0 6px 14px}.timeline .now{border-left:2px solid var(--ok);margin-left:-2px}.timeline .meta{color:var(--muted)}
.doc h3{font-size:17px}.doc h4{font-size:15px;letter-spacing:0;text-transform:none;color:var(--fg);margin:20px 0 6px}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;overflow-x:auto;font-size:13px}
figure{margin:16px 0;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px}figure svg{display:block;max-width:100%;height:auto;margin:0 auto}
figure text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif}figcaption{font-size:14px;color:var(--muted);margin-top:12px}
details{margin:8px 0}details>summary{cursor:pointer;font-size:14px;color:var(--info)}
"""


COPY_SCRIPT = """<script>
document.getElementById("copy").addEventListener("click", function (event) {
  var button = event.currentTarget, text = document.getElementById("page-md").textContent;
  function say(word) { button.textContent = word; setTimeout(function () { button.textContent = "Copy page as Markdown"; }, 1600); }
  navigator.clipboard.writeText(text).then(function () { say("Copied"); }, function () { say("Copy failed: open page.md"); });
});
</script>"""


def spec_link(target):
    """Where a link between specification files points on the page."""
    if target.startswith(("https://", "#")):
        return target
    if target.startswith("contracts/"):
        name = target[len("contracts/"):].removesuffix(".md")
        return f"#{name}" if name else "#contracts"
    return {"claims.json": "#contracts", "repos.json": "#repos"}.get(target, "#doc-" + target.removesuffix(".md"))


def timeline_html(revisions, current, base):
    if not revisions:
        return ""
    items = []
    for index, revision in enumerate(revisions):
        here = current is not None and revision["revision"] == current["revision"]
        href = base if index == 0 else f'{base}r/{revision["revision"]}/'
        extra = "".join(f" · {html.escape(revision[key])}" for key in ("event", "decision") if revision[key])
        items.append(f'<li class="{"now" if here else ""}"><a href="{href}"><code>{revision["revision"]}</code></a> '
                     f'{html.escape(revision["subject"])}<br><span class="meta">{date(revision["at"])}'
                     f'{" · latest" if index == 0 else ""}{" · shown" if here else ""}{extra} · '
                     f'<a href="{SELF_URL}/commit/{revision["commit"]}">what changed</a></span></li>')
    return (f'<details class="timeline"><summary>Revision timeline ({len(revisions)} revisions)</summary>'
            f'<ol>{"".join(items)}</ol></details>')


def page(files, revision, revisions, base="", release_document=None, live_result=None, dot=render_dot, repo_pages=False):
    """One revision of the specification as a page. `base` is the path back to the site root."""
    claims = json.loads(files["claims.json"])
    repos = json.loads(files["repos.json"])
    latest = not revisions or revision is None or revision["revision"] == revisions[0]["revision"]
    nav = [("#doc-README", "Overview")]

    docs = []
    for name, text in documents(files):
        stem = name.removesuffix(".md")
        if name == "README.md":
            text = re.sub(r"\A\s*#\s+.*\n", "# Overview\n", text, count=1)
            docs.append(f'<section class="doc" id="doc-{stem}">{md.to_html(text, spec_link, shift=1)}'
                        f'<h3>About this page</h3>{md.to_html(ABOUT, spec_link, shift=1)}</section>')
        else:
            docs.append(f'<section class="doc" id="doc-{stem}">{md.to_html(text, spec_link, shift=1)}</section>')
            nav.append((f"#doc-{stem}", (re.search(r"^#\s+(.+)$", text, re.M) or [None, stem])[1]))

    counts = {level: sum(c["level"] == level for c in claims["claims"]) for level in spec.LEVELS}
    level_tiles = "".join(f'<div class="tile {level}"><b>{counts[level]}</b><span>{level}</span></div>' for level in spec.LEVELS)
    levels = "".join(f'<li><span class="level {level}">{level}</span> {html.escape(spec.LEVEL_TEXT[level])}</li>' for level in spec.LEVELS)
    subjects = []
    for subject, info in claims["subjects"].items():
        cards = "".join(claim_html(c) for c in claims["claims"] if c["id"].split("/")[0] == subject)
        subjects.append(f'<h3 id="{subject}">{html.escape(info["title"])}</h3><p>{rich(info["intro"])}</p>{cards}')
    nav.append(("#contracts", "Contracts"))

    charts = []
    for name, caption, source in flowcharts(files):
        inside = [repo["repository"] for repo in repos["repos"] if mentions(repo["repository"], source)]
        listed = ", ".join((f'<a href="{base}repo/{repo_slug(r)}.html"><code>{html.escape(r)}</code></a>' if repo_pages
                            else f"<code>{html.escape(r)}</code>") for r in inside)
        charts.append(f'<figure id="flow-{name}">{dot(source)}<figcaption>{html.escape(caption)}'
                      + (f"<br>Repositories in this flow: {listed}." if inside else "")
                      + f'<details><summary>Graphviz source (<code>flowcharts/{name}.dot</code>)</summary>'
                      f"<pre><code>{html.escape(source, quote=False)}</code></pre></details></figcaption></figure>")
    flow_section = ""
    if charts:
        flow_section = f'<h2 id="flowcharts">Flowcharts</h2>{"".join(charts)}'
        nav.append(("#flowcharts", "Flowcharts"))

    def repo_cell(repo):
        name = f'<code>{html.escape(repo["repository"])}</code>'
        return f'<a href="{base}repo/{repo_slug(repo["repository"])}.html">{name}</a>' if repo_pages else name
    repo_rows = "".join(
        f'<tr><td>{repo_cell(repo)}</td><td>{repo["source"]}</td>'
        f'<td>{"yes" if repo["tcb"] else "no"}</td><td>{rich(repo["role"])}</td></tr>' for repo in repos["repos"])
    nav.append(("#repos", "Repositories"))

    state = ""
    if latest:
        state = (f'<h2 id="live">Live comparison</h2>{live_html(live_result)}'
                 '<h2 id="releases">Accepted releases</h2><p>A release ties a compose hash to public source. Each workload\'s '
                 "accepted list says which releases stand now. Both are signed by the workflow that wrote them.</p>"
                 f"{releases_html(release_document)}")
        nav += [("#live", "Live comparison"), ("#releases", "Accepted releases")]
    nav.append(("#programs", "For programs"))

    files_for_programs = [("page.md", "this page as one Markdown file"), (f"{base}llms.txt", "where a program should start"),
                          (f"{base}claims.json", "every claim with its evidence and check"),
                          (f"{base}releases.json", "accepted releases and their compose hashes"),
                          (f"{base}live.json", "the last live comparison"), (f"{base}repos.json", "the repositories involved"),
                          (f"{base}revisions.json", "every revision of this specification")]
    file_list = "".join(f'<li><a href="{href}"><code>/{href.removeprefix(base)}</code></a> {text}</li>' for href, text in files_for_programs)

    if revision:
        line = f'Revision <code>{revision["revision"]}</code> · {date(revision["at"])} · {html.escape(revision["subject"])}'
    else:
        line = "Not a committed revision: built from a working tree with changes."
    past = "" if latest else (f'<div class="box past">You are reading a past revision. Live data is on the '
                              f'<a href="{base}">latest revision</a>.</div>')
    markdown = page_markdown(files, revision, release_document if latest else None, live_result if latest else None)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{TITLE}</title><style>{CSS}</style></head>
<body><main>
<div class="titlerow"><h1>Phala confidential inference: what we claim, and how to check it</h1>
<button id="copy" type="button">Copy page as Markdown</button></div>
<p class="lead">{html.escape(LEAD)}</p>
<p class="rev">{line}</p>
{timeline_html(revisions, revision, base)}{past}
<nav>{"".join(f'<a href="{href}">{html.escape(text)}</a>' for href, text in nav)}</nav>

{"".join(docs)}

<h2 id="contracts">Contracts</h2>
<p>Each contract is one statement with its evidence, the steps to check it, and what it does not cover.</p>
<div class="tiles">{level_tiles}</div><ul class="legend">{levels}</ul>
{''.join(subjects)}

{flow_section}

<h2 id="repos">Repositories</h2>
<div class="scroll"><table><thead><tr><th>Repository</th><th>Source</th><th>Can reach protected data</th><th>Role</th></tr></thead>
<tbody>{repo_rows}</tbody></table></div>

{state}

<h2 id="programs">For programs</h2>
<div class="box"><ul>{file_list}</ul></div>

<footer>Built from <a href="{SELF_URL}">{SELF_URL.removeprefix('https://')}</a>. Workload sources and releases:
<a href="{MODELS_URL}">{MODELS_URL.removeprefix('https://')}</a>.</footer>
</main>
<script type="text/plain" id="page-md">{html.escape(markdown, quote=False)}</script>
{COPY_SCRIPT}
</body></html>
"""


def repo_page(repo, files, release_document):
    """One repository: what it is, where it appears, and which contracts name it."""
    name = repo["repository"]
    claims = json.loads(files["claims.json"])
    flows = [(chart, caption) for chart, caption, source in flowcharts(files) if mentions(name, source)]
    named = [c for c in claims["claims"] if mentions(name, json.dumps(c))]
    named += [c for c in claims["claims"] if c not in named and mentions(name, claims["subjects"][c["id"].split("/")[0]]["intro"])]
    link = (f'<p><a href="https://github.com/{html.escape(name)}">github.com/{html.escape(name)}</a> · '
            f'<a href="https://github.com/{html.escape(name)}/releases">releases</a></p>' if repo["source"] == "public"
            else "<p>The source of this repository is not public.</p>")
    reach = ("Its code runs where it can reach protected data, so a change to it can change what is true of the service."
             if repo["tcb"] else "Its code does not run where it can reach protected data.")
    flow_list = "".join(f'<li><a href="../#flow-{chart}"><code>{chart}</code></a> {html.escape(caption)}</li>' for chart, caption in flows)
    claim_list = "".join(f'<li><a href="../#{html.escape(c["id"])}"><code>{html.escape(c["id"])}</code></a> '
                         f'<span class="level {c["level"]}">{c["level"]}</span> {rich(c["claim"])}</li>' for c in named)
    accepted = ""
    if name == MODELS_URL.removeprefix("https://github.com/"):
        accepted = f"<h2>Accepted releases</h2>{releases_html(release_document)}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(name)} · {TITLE}</title><style>{CSS}</style></head>
<body><main>
<p class="rev"><a href="../">Back to the specification</a></p>
<h1><code style="font-size:inherit">{html.escape(name)}</code></h1>
<p class="lead">{rich(repo["role"])}</p>
{link}
<p><span class="level {"declared" if repo["tcb"] else "source"}">{"in the trusted base" if repo["tcb"] else "outside the trusted base"}</span> {reach}</p>
<h2>Flowcharts it appears in</h2>{f"<ul>{flow_list}</ul>" if flow_list else "<p>None.</p>"}
<h2>Contracts that name it</h2>{f"<ul>{claim_list}</ul>" if claim_list else "<p>None.</p>"}
{accepted}
</main></body></html>
"""


def build(out, models=None, live_path=None, revisions=None, dot=render_dot, root=ROOT):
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

    shown = revisions if current else [None] + revisions  # an uncommitted tree is listed before the history
    (out / "index.html").write_text(page(files, current, revisions, "", release_document, live_result, dot, repo_pages=True))
    (out / "page.md").write_text(page_markdown(files, current, release_document, live_result))
    for revision in shown[1:]:
        directory = out / "r" / revision["revision"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(page(revision["files"], revision, revisions, "../../", dot=dot))
        (directory / "page.md").write_text(page_markdown(revision["files"], revision))
    (out / "repo").mkdir(exist_ok=True)
    for repo in repos["repos"]:
        (out / "repo" / f"{repo_slug(repo['repository'])}.html").write_text(repo_page(repo, files, release_document))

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
    return sorted(path.name for path in out.iterdir())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--models", type=Path, help="clone of confidential-models, with tags")
    parser.add_argument("--live", type=Path, help="a live.json written by live.py")
    args = parser.parse_args(argv)
    print(" ".join(build(args.out, args.models, args.live)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
