# Flowcharts

Each file is a Graphviz graph of one path through the service. A box that names a repository is that
repository's code at a pinned version; an edge is a relationship a claim describes.

- `request.dot`: how one request is served, and who verifies whom.
- `release.dot`: from source to an accepted release.
- `check.dot`: how a running CVM is tied back to an accepted release.
