#!/usr/bin/env python3
"""List the releases of every public repository in repos.json, and every public repository of the
organisations it names: repo_releases.py --out repo-releases.json

For each repository in repos.json this reads its GitHub Releases (newest first, drafts left out) and the commit
each tag points at. `inventory` is every public repository of the organisations, so the site can list the ones
that are not part of the service too. site.py shows both. Needs the GitHub CLI (`gh`) and network access; the
data is public. Standard library only.
"""
import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec

LIMIT = 30


def gh(path):
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"gh api {path}: {result.stderr.strip().splitlines()[-1] if result.stderr.strip() else 'failed'}")
    return json.loads(result.stdout)


def releases(repository, api=gh):
    """[{tag, commit, published_at, url}] of one repository, newest first. A repository that publishes no GitHub
    Release lists its tags instead, without dates."""
    tags = api(f"repos/{repository}/tags?per_page=100")
    commits = {tag["name"]: tag["commit"]["sha"] for tag in tags}
    out = []
    for release in api(f"repos/{repository}/releases?per_page={LIMIT}"):
        if not release["draft"]:
            out.append({"tag": release["tag_name"], "commit": commits.get(release["tag_name"]),
                        "published_at": release["published_at"], "url": release["html_url"]})
    if not out:
        out = [{"tag": tag["name"], "commit": tag["commit"]["sha"], "published_at": None,
                "url": f"https://github.com/{repository}/tree/{tag['name']}"} for tag in tags[:LIMIT]]
    return out


def inventory(organisation, api=gh):
    """[{repository, description, archived}] of every public repository of one organisation, by name."""
    found, page = [], 1
    while True:
        batch = api(f"orgs/{organisation}/repos?type=public&per_page=100&page={page}")
        found += [{"repository": repo["full_name"], "description": repo["description"] or "", "archived": repo["archived"]}
                  for repo in batch]
        if len(batch) < 100:
            return sorted(found, key=lambda repo: repo["repository"].lower())
        page += 1


def collect(repos, api=gh, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return {"schema": "repo-releases/v1", "fetched_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "repos": {repo["repository"]: releases(repo["repository"], api) for repo in repos["repos"] if repo["source"] == "public"},
            "inventory": {organisation: inventory(organisation, api) for organisation in repos.get("organisations", [])}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        document = collect(spec.load()[1])
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(document, indent=2) + "\n")
    print(", ".join(f"{name}: {len(found)}" for name, found in document["repos"].items()))
    print(", ".join(f"{name}: {len(found)} public repositories" for name, found in document["inventory"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
