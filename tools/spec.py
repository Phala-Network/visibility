#!/usr/bin/env python3
"""Check the claims and write their generated pages: spec.py check | spec.py build

specification/claims.json is the source of the claims. `build` writes one page per subject under
specification/contracts/ from it; `check` validates the data and fails if those pages are out of date.
Standard library only.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "specification"
LEVELS = ("cryptographic", "source", "declared")
LEVEL_TEXT = {"cryptographic": "Checkable from quotes, signatures and hashes.",
              "source": "True of public source that a cryptographic claim pins. Check by reading it.",
              "declared": "Not checkable from outside today. Phala's statement."}
CLAIM_KEYS = {"id", "level", "claim", "evidence", "check", "limits"}


def load():
    return json.loads((SPEC / "claims.json").read_text()), json.loads((SPEC / "repos.json").read_text())


def problems(claims, repos):
    found = []
    subjects = claims.get("subjects", {})
    seen = set()
    for claim in claims.get("claims", []):
        name = claim.get("id", "?")
        if set(claim) != CLAIM_KEYS:
            found.append(f"{name}: keys must be exactly {sorted(CLAIM_KEYS)}")
            continue
        if not re.fullmatch(r"[a-z][a-z-]*/[a-z0-9][a-z0-9-]*", name):
            found.append(f"{name}: an id is <subject>/<short-name> in lower case")
            continue
        if name in seen:
            found.append(f"{name}: used twice")
        seen.add(name)
        if name.split("/")[0] not in subjects:
            found.append(f"{name}: subject has no entry in `subjects`")
        if claim["level"] not in LEVELS:
            found.append(f"{name}: level must be one of {LEVELS}")
        if not claim["claim"].strip() or not claim["evidence"]:
            found.append(f"{name}: needs a claim and at least one piece of evidence")
        if claim["level"] != "declared" and not claim["check"]:
            found.append(f"{name}: a {claim['level']} claim needs a check")
        if claim["level"] == "declared" and not claim["limits"] and claim["check"]:
            found.append(f"{name}: a declared claim with a check should say in limits why it is not a higher level")
        for field in ("evidence", "check", "limits"):
            if not isinstance(claim[field], list) or not all(isinstance(item, str) and item.strip() for item in claim[field]):
                found.append(f"{name}: {field} must be a list of non-empty strings")
    text = re.sub(r"https://\S+", "", json.dumps(claims["claims"]))  # a URL path is not a claim id
    for reference in set(re.findall(r"\b((?:%s)/[a-z0-9][a-z0-9-]*)\b" % "|".join(map(re.escape, subjects)), text)):
        if reference not in seen and not reference.startswith(("workload/<", "gateway/<")):
            found.append(f"a claim refers to {reference}, which does not exist")
    organisations = repos.get("organisations")
    if not isinstance(organisations, list) or not organisations or not all(isinstance(name, str) for name in organisations):
        found.append("repos.json: `organisations` must list the organisations whose public repositories are inventoried")
        organisations = []
    names = [repo.get("repository") for repo in repos.get("repos", [])]
    if len(set(names)) != len(names):
        found.append("repos.json lists a repository twice")
    for repo in repos.get("repos", []):
        if set(repo) != {"repository", "group", "source", "tcb", "role"} or repo["source"] not in ("public", "closed") \
                or not isinstance(repo["tcb"], bool):
            found.append(f"repos.json: bad entry {repo.get('repository')}")
        elif repo["tcb"] and repo["source"] != "public":
            found.append(f"repos.json: {repo['repository']} can reach protected data but is not public")
        elif repo["source"] == "public" and repo["repository"].split("/")[0] not in organisations:
            found.append(f"repos.json: {repo['repository']} is in an organisation that `organisations` does not list")
    if found:
        return found  # the pages are rendered from valid data only
    for subject in subjects:
        page = SPEC / "contracts" / f"{subject}.md"
        if not page.exists() or page.read_text() != render(subject, claims):
            found.append(f"specification/contracts/{subject}.md is out of date: run tools/spec.py build")
    return found


def linked(text):
    return re.sub(r"(?<![\w(/`])(https://[^\s)]+[^\s).,;:])", r"<\1>", text)


def render(subject, claims):
    info = claims["subjects"][subject]
    lines = [f"# {info['title']}", "", "<!-- Generated from ../claims.json by tools/spec.py. Edit the data, not this page. -->", "",
             linked(info["intro"]), ""]
    for claim in (c for c in claims["claims"] if c["id"].split("/")[0] == subject):
        lines += [f"## `{claim['id']}`", "", claim["claim"], "", f"**Level:** `{claim['level']}`. {LEVEL_TEXT[claim['level']]}", "",
                  "**Evidence**", ""] + [f"- {linked(item)}" for item in claim["evidence"]] + [""]
        if claim["check"]:
            lines += ["**Check**", ""] + [f"{number}. {linked(item)}" for number, item in enumerate(claim["check"], 1)] + [""]
        if claim["limits"]:
            lines += ["**Limits**", ""] + [f"- {linked(item)}" for item in claim["limits"]] + [""]
    return "\n".join(lines)


def main(argv):
    claims, repos = load()
    if argv[1:] == ["build"]:
        (SPEC / "contracts").mkdir(exist_ok=True)
        for subject in claims["subjects"]:
            (SPEC / "contracts" / f"{subject}.md").write_text(render(subject, claims))
    elif argv[1:] != ["check"]:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(claims, repos)
    for problem in found:
        print(problem, file=sys.stderr)
    if not found:
        counts = {level: sum(c["level"] == level for c in claims["claims"]) for level in LEVELS}
        print(f"{len(claims['claims'])} claims: " + ", ".join(f"{count} {level}" for level, count in counts.items()))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
