#!/usr/bin/env python3
"""Build the static site: one page for people, and the same content as files for programs.

    site.py --out DIR [--models PATH] [--live live.json]

Writes DIR/index.html and, beside it,
    claims.json, repos.json   copies of specification/
    releases.json             per workload: its models, CVMs, accepted list, and each accepted release's hashes
    live.json                 the last live comparison, when --live is given
    llms.txt                  where a program should start

--models is a clone of confidential-models with its tags; without it releases.json is not written. The site
indexes evidence and holds none: every value on it can be recomputed from the sources it links.
Standard library only.
"""
import argparse
import html
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live
import spec

MODELS_URL = "https://github.com/Phala-Network/confidential-models"
SELF_URL = "https://github.com/Phala-Network/visibility"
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
    return f"""# Phala confidential inference: claims and how to check them

This site lists what Phala states about its confidential inference service, the evidence for each statement
and the steps to check it. It holds no evidence itself. Do not trust a value because it appears here:
recompute it from the sources named in each claim.

## Files

- /claims.json: {len(claims['claims'])} claims ({', '.join(f'{count} {level}' for level, count in counts.items())}).
  Each has `id`, `level`, `claim`, `evidence`, `check` and `limits`.
- /repos.json: every repository involved, and whether its code can reach protected data (`tcb`).
- /releases.json: per workload, the accepted releases and the compose hash of each CVM in them.
- /live.json: the last comparison of what the gateway verified with the accepted releases.

## Levels

- cryptographic: {spec.LEVEL_TEXT['cryptographic']}
- source: {spec.LEVEL_TEXT['source']}
- declared: {spec.LEVEL_TEXT['declared']}

## Order of work

1. Verify the gateway first (claims `gateway/*`): its quote, its compose, the TLS key it binds.
2. Read what the gateway verified at /v1/aci/sessions on the gateway's hostname.
3. For a workload, verify the release signature and the accepted list's signature with `gh attestation verify`,
   then recompute the compose hashes with the renderer at that tag in {MODELS_URL}.
4. Report `declared` claims as not checked. They are listed so that it is clear what rests on trust.

Sources: {SELF_URL} (this site), {MODELS_URL} (workload sources and releases).
"""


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
"""


def page(claims, repos, release_document, live_result):
    counts = {level: sum(c["level"] == level for c in claims["claims"]) for level in spec.LEVELS}
    level_tiles = "".join(f'<div class="tile {level}"><b>{counts[level]}</b><span>{level}</span></div>' for level in spec.LEVELS)
    levels = "".join(f'<li><span class="level {level}">{level}</span> {html.escape(spec.LEVEL_TEXT[level])}</li>' for level in spec.LEVELS)
    subjects = []
    for subject, info in claims["subjects"].items():
        cards = "".join(claim_html(c) for c in claims["claims"] if c["id"].split("/")[0] == subject)
        subjects.append(f'<h3 id="{subject}">{html.escape(info["title"])}</h3><p>{rich(info["intro"])}</p>{cards}')
    repo_rows = "".join(
        f'<tr><td><code>{html.escape(repo["repository"])}</code></td><td>{repo["source"]}</td>'
        f'<td>{"yes" if repo["tcb"] else "no"}</td><td>{rich(repo["role"])}</td></tr>' for repo in repos["repos"])
    files = [("llms.txt", "where a program should start"), ("claims.json", "every claim with its evidence and check"),
             ("releases.json", "accepted releases and their compose hashes"), ("live.json", "the last live comparison"),
             ("repos.json", "the repositories involved")]
    file_list = "".join(f'<li><a href="{name}"><code>/{name}</code></a> {text}</li>' for name, text in files)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Phala confidential inference: claims and how to check them</title><style>{CSS}</style></head>
<body><main>
<h1>Phala confidential inference: what we claim, and how to check it</h1>
<p class="lead">Every statement here names its evidence and the steps to check it. This site holds no evidence
itself: each value can be recomputed from the sources it links.</p>
<nav><a href="#live">Live comparison</a><a href="#releases">Accepted releases</a><a href="#claims">Claims</a>
<a href="#repos">Repositories</a><a href="#programs">For programs</a></nav>

<h2 id="live">Live comparison</h2>{live_html(live_result)}

<h2 id="releases">Accepted releases</h2>
<p>A release ties a compose hash to public source. Each workload's accepted list says which releases stand now.
Both are signed by the workflow that wrote them.</p>{releases_html(release_document)}

<h2 id="claims">Claims</h2>
<div class="tiles">{level_tiles}</div><ul class="legend">{levels}</ul>
{''.join(subjects)}

<h2 id="repos">Repositories</h2>
<div class="scroll"><table><thead><tr><th>Repository</th><th>Source</th><th>Can reach protected data</th><th>Role</th></tr></thead>
<tbody>{repo_rows}</tbody></table></div>

<h2 id="programs">For programs</h2>
<div class="box"><ul>{file_list}</ul></div>

<footer>Built from <a href="{SELF_URL}">{SELF_URL.removeprefix('https://')}</a>. Workload sources and releases:
<a href="{MODELS_URL}">{MODELS_URL.removeprefix('https://')}</a>.</footer>
</main></body></html>
"""


def build(out, models=None, live_path=None):
    claims, repos = spec.load()
    found = spec.problems(claims, repos)
    if found:
        raise SystemExit("\n".join(found))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    release_document = releases(models) if models else None
    live_result = json.loads(Path(live_path).read_text()) if live_path else None
    (out / "index.html").write_text(page(claims, repos, release_document, live_result))
    (out / "llms.txt").write_text(llms_txt(claims))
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
