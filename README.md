# visibility

The claims Phala makes about its confidential inference, and the checks that compare them with what is running.

| Path | Contents |
| --- | --- |
| [`specification/`](specification/README.md) | The claims: what is stated, at which level it can be checked, with what evidence and how. |
| `tools/spec.py` | Validates the claims' data and generates their contract pages. |
| `tools/live.py` | Compares the CVMs the gateway has verified with the releases `confidential-models` accepts. |
| `tools/site.py` | Builds the static site. The page starts with what to hand to an agent, then shows what is running now as a chain of evidence per tracked CVM, the claims sorted by how far each can be checked, and every revision; diagrams, documents and repositories follow as reference. Also writes `page.md` (the whole page as Markdown), one check per CVM under `tasks/`, a page per repository and per past revision, and `claims.json`, `releases.json`, `live.json`, `repos.json`, `revisions.json` and `llms.txt` for programs. |
| `tools/md.py` | The Markdown renderer `site.py` uses. |
| `tools/flow.py` | Draws each flow of `specification/flows.json` on a grid. |
| `tools/repo_releases.py` | Lists the releases of every public repository in `repos.json`, for the repository pages. |

Start with [specification/README.md](specification/README.md).

## Live comparison

The gateway verifies each upstream CVM's TDX quote before it forwards a request and lists what it verified at
`https://inference.phala.com/v1/aci/sessions`, without authentication. `tools/live.py` reads that list and, for every
Phala CVM in it, looks up the attested compose hash in a clone of
[confidential-models](https://github.com/Phala-Network/confidential-models):

```sh
git clone https://github.com/Phala-Network/confidential-models
python3 tools/live.py --models confidential-models --out live.json   # needs gh, signed in
```

| Status | Meaning |
| --- | --- |
| `accepted` | The hash is the CVM's in a release that the workload's `accepted-releases.json` lists. |
| `not-accepted` | The hash is the CVM's in a release that the list does not hold: revoked, or not accepted yet. |
| `unknown` | The endpoint is a tracked CVM's, and no release of its workload renders that hash. |
| `untracked` | The endpoint belongs to no workload in `confidential-models`. |

The command exits 1 on any `not-accepted` or `unknown` session, and with `--strict` on any `untracked` one.

Hashes are recomputed from the tagged source with that tag's own renderer, so the result does not depend on
release assets. The session list is trusted as served: verify the gateway's own attestation
(`/v1/aci/attestation`) first. A CVM the gateway currently has no session for is listed under `no_session`; this
check says nothing about it.

It also reads the gateway's model lists and, for every model they give Phala as a provider, asks the gateway
which sessions serve that model ID (`/v1/aci/sessions?model=ID`). `models` in the result holds, per model ID, the
Phala sessions for it, classified as above. The site's list is built from that: one row per model ID, and a model
with no Phala session has no machine serving it now.

The `Publish site` workflow runs this comparison about every hour, and on every push to `main`. It publishes the
site with the result and keeps one issue, labelled `live-mismatch`, open while a session is `not-accepted` or
`unknown`, or the comparison cannot run. Each run starts the next one after a wait. To refresh the site right after
a change to what runs, start a run by hand: `gh workflow run pages.yml -R Phala-Network/visibility`.

Python 3.12 or later, no packages.
