# CI

*(This file is `CI.md`, not `README.md`, on purpose: GitHub shows
`.github/README.md` on the repository landing page in preference to the root
one, so a README here hides the project's own.)*

Everything here runs on GitHub-hosted runners with public actions and the token
GitHub issues to the job. There are no secrets to provision — `GITHUB_TOKEN`
covers the image push to ghcr.io.

| File | Does |
| --- | --- |
| `workflows/ci.yml` | ruff, then pytest on SQLite **and** Postgres, then build the image and run the suite inside it — and on a push to main, publish `dev` |
| `workflows/release.yml` | on a `v*` tag: re-verify, then push a multi-arch (amd64 + arm64) image and the Helm chart to ghcr.io and open a Release |
| `workflows/docs.yml` | publish `docs/` to GitHub Pages |
| `dependabot.yml` | weekly Python updates (grouped), moving `uv.lock`, monthly actions and Docker |

## Python versions — tested, not assumed

CI tests **every version `requires-python` claims**, from its floor up to the
version the image ships. If one ever has to be dropped, narrow `requires-python`
— do not quietly stop testing it.

Postgres runs on one interpreter, the one the image ships: the version the
Dockerfile's base pins. The interpreter and the backend are independent axes,
so the full cross product would be twice the jobs to learn what these tell us.

No workflow names a version. `tools/python_versions.py` reads the Dockerfile
and `requires-python`, and CI's `tree` job and a release's `verify` job take
their versions from it, so when Dependabot moves the base, CI follows. Each
version the workflows named by hand went stale the next time the base moved.
`tests/test_workflows.py` refuses one written into a workflow again.

A new Python can still fail CI for a real reason: a dependency with no wheel
for it yet. The base bump on 2026-12-01 needed nine packages upgraded in
`uv.lock` first, which a Dependabot Docker PR cannot do, and its image build
said so.

## Two things that look like decoration and are not

**`known-first-party` is set explicitly in `pyproject.toml`.** Ruff otherwise
infers first-party packages from the layout, and `appcore` is a dependency
rather than a directory here — so inference would sort it as third-party in
this repo and first-party in its own. Saying which packages are ours makes the
same file sort the same way wherever it is checked out.

**The image is built on every pull request**, not only at release. A Dockerfile
that stopped working is otherwise discovered at the moment you most want a
release, and its `test` stage runs the suite against the layers the app actually
ships from — including OCR, which skips on a runner without Tesseract.

## Docker Hub's images, through Google's mirror

GitHub's runners share addresses, and Docker Hub rate-limits anonymous pulls by
address: on 2026-10-09 every job that pulled an image failed before a test ran.
So CI pulls Docker Hub's images through `mirror.gcr.io`, Google's mirror of it,
with the same digests. Two rules follow, and
`tests/test_workflows.py::test_every_image_build_pulls_docker_hub_through_the_mirror`
holds both:

- **The Dockerfile names Docker Hub, not the mirror** (`docker.io/library/python:…`).
  Dependabot reads an image's tags from the registry its FROM line names, and
  the mirror lists only tags someone has pulled through it.
- **Every build goes through a buildx builder set up with the mirror**
  (`buildkitd-config-inline` on `setup-buildx-action`). Plain `docker build` uses
  the Docker daemon's own builder, which pulls from Docker Hub directly. If the
  mirror itself fails, BuildKit falls back to Docker Hub, so a rate limit can
  still show up then, naming `registry-1.docker.io`.

`services:` images and the actions' own builder images name the mirror directly:
Dependabot never reads those.

## A merge does not re-run what its pull request passed

A pull request's run tests the pull request merged into main, and once every
job has passed it records the tree it tested, as an artifact named
`passed-<tree>`. A push to main that lands that same tree skips the tests and
publishes `dev`. One that lands anything else, because main moved after the
run or because the push came from no pull request, runs everything. A fork's
runs never count: its pull request runs the workflow as the fork wrote it.

## Two channels, one branch

| Tag | From | For |
| --- | --- | --- |
| `dev`, `sha-<commit>` | every push to main | trying a change out |
| `X.Y.Z`, `X.Y`, `latest` | a `vX.Y.Z` tag | everybody else |

A prerelease tag (`v1.0.0-rc1`) publishes its own version and **leaves `latest`
alone** — that is `flavor: latest=auto` in release.yml, and the reason it is not
`latest=true`.

**The tag is the version, and nothing in the tree is.** The release packages
the Helm chart with the tag as its version and its `appVersion`, which picks
the image it runs, and the project reads its version from the tag through
hatch-vcs. So a release needs no commit first, and there is no number to forget:
one kept by hand in Chart.yaml said 0.64.0 for five releases (decisions.md #137).

There is deliberately no long-lived `dev` branch. It would be exactly as public
as `main`, so it would relocate the noisy history rather than remove it. What
keeps `main` readable is that a pull request merges as one commit per change,
squashed or rebased, and the twenty it took to get there never leave the
machine they were written on.
