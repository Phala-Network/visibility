# Flowcharts

Each file is a Graphviz graph of one path through the service, read in the order of the file names. Its
leading comment is "<title>: <what it shows>". A node or cluster carries one `class`:

- `repo`: a repository's code at a pinned version
- `cvm`: an attested confidential VM
- `private`: something Phala operates that is not attested
- `evidence`: a release artifact, signature, quote or published record
- `step`: a build, release or run step
- `input`: a party outside Phala
- `group`: a plain grouping

A dashed edge with class `optional` is a path that carries no protected data or that anyone may take.
