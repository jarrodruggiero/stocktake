"""The workflows are checked against the repository they run in.

A release failed on `ruff check app appcore tests tools`: `appcore` left this
repository to become a pinned dependency, `ci.yml` was corrected at the time
and `release.yml` was not. Nothing noticed for three merges, because the
release workflow runs **only on a tag push** — so its first run after the move
was the release itself.

That is the shape of the problem worth guarding. A workflow that runs on every
pull request is tested constantly by being used; one that runs on a tag is
exercised at the worst possible moment. These tests read the YAML and hold it
against the tree, so a path that stops existing fails here rather than in the
middle of cutting a version.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _steps(workflow: Path):
    """Every step of every job, with the job name, as (job, step) pairs."""
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    for job_name, job in (document.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            yield job_name, step


def _ruff_paths(workflow: Path) -> list[tuple[str, str]]:
    """(job, path) for every path handed to `ruff check`.

    Steps carrying a `working-directory` are skipped: their arguments are
    relative to somewhere that may only exist once the job has checked it out,
    which is exactly how `ci.yml` runs appcore's own suite.
    """
    found = []
    for job_name, step in _steps(workflow):
        if step.get("working-directory"):
            continue
        for line in str(step.get("run") or "").splitlines():
            match = re.search(r"ruff check\s+([^\n|&;]+)", line)
            if match:
                found.extend((job_name, arg) for arg in match.group(1).split()
                             if not arg.startswith("-"))
    return found


def test_there_are_workflows_to_check():
    """An empty sweep proves nothing — the guard's own smoke test."""
    assert len(WORKFLOWS) >= 2
    assert any(_ruff_paths(w) for w in WORKFLOWS)


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_every_linted_path_exists(workflow: Path):
    """The failure this file was written for.

    `appcore` sat in `release.yml` for three merges after it stopped being a
    directory here, and the first thing to notice was a release.
    """
    missing = [(job, path) for job, path in _ruff_paths(workflow)
               if not (ROOT / path).exists()]

    assert not missing, (
        f"{workflow.name} lints paths that do not exist: {missing}"
    )


def test_the_release_lints_exactly_what_ci_lints():
    """They are the same gate, so they must not drift.

    The release runs its own verify because a tag can point anywhere — CI
    having passed on some commit says nothing about the one being tagged. That
    only holds while the two check the same thing; a path added to one and not
    the other makes the release weaker than the pull request that preceded it,
    in the direction nobody looks.

    If they ever need to differ, change this test and say why in the same
    commit.
    """
    lints = {
        workflow.name: sorted(path for _job, path in _ruff_paths(workflow))
        for workflow in WORKFLOWS
        if _ruff_paths(workflow)
    }

    assert lints["release.yml"] == lints["ci.yml"], lints


def _release_steps() -> tuple[list[dict], dict | None]:
    """release.yml's steps in order, and the one that looks for a release."""
    steps = [step for _job, step in _steps(RELEASE)]
    return steps, next((s for s in steps if s.get("id") == "existing"), None)


def test_a_release_written_by_hand_keeps_its_notes():
    """Decision #129. Publishing a release in GitHub's UI pushes its tag, so the
    release already exists when this workflow runs, and the step that writes
    notes replaces whatever it finds. It may only run when there is none yet."""
    steps, check = _release_steps()
    writers = [s for s in steps
               if str(s.get("uses", "")).startswith("softprops/action-gh-release")]

    assert writers, "release.yml no longer writes a release — update this test"
    assert check is not None, "nothing looks for a release that already exists"
    assert steps.index(check) < min(steps.index(w) for w in writers)
    for writer in writers:
        assert writer.get("if") == "steps.existing.outputs.found == 'false'", writer


def test_the_release_verifies_the_commit_it_publishes():
    """Every job checks out the same commit, on a tag push and on a manual run.

    A manual run starts from the default branch and names its tag in
    `inputs.tag`. `verify` checked out without a `ref`, so a manual run tested
    the default branch and then published the tag. Its tests had never run on
    what it published, which is the one thing `verify` is there to prevent.
    """
    refs = {}
    for job_name, step in _steps(RELEASE):
        if str(step.get("uses", "")).startswith("actions/checkout@"):
            refs.setdefault(job_name, []).append((step.get("with") or {}).get("ref"))

    assert {"verify", "publish"} <= set(refs), refs
    assert all(ref == "${{ inputs.tag || github.ref }}"
               for job in refs.values() for ref in job), refs


@pytest.mark.parametrize("listed, gh_exit, expected", [
    ("https://github.com/o/r/releases/tag/v1.0.0", 0, "found=true"),
    ("", 0, "found=false"),
    # The API failed. Stopping is the only safe answer: "not found" would go
    # on to write over the notes this check exists to protect.
    ("", 1, None),
], ids=["exists", "absent", "api-failed"])
def test_the_release_check_says_whether_one_exists(tmp_path, listed, gh_exit, expected):
    """The check's own script, run against a stand-in `gh` as Actions runs it."""
    _steps_, check = _release_steps()
    assert check is not None, "nothing looks for a release that already exists"
    fake = tmp_path / "gh"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {tmp_path}/args\n"
                    f"printf '%s' '{listed}'\nexit {gh_exit}\n", encoding="utf-8")
    fake.chmod(0o755)
    output = tmp_path / "github_output"
    output.touch()

    result = subprocess.run(
        ["bash", "-e", "-c", check["run"]], capture_output=True, text=True,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output),
             "GITHUB_REPOSITORY": "o/r", "TAG": "v1.0.0"})

    # Every release, every page: the lookup by tag skips drafts, and one page
    # stops at 30 releases, so a re-run for an older tag would miss its own.
    asked = (tmp_path / "args").read_text(encoding="utf-8").splitlines()
    assert "repos/o/r/releases" in asked and "--paginate" in asked, asked
    if expected is None:
        assert result.returncode != 0
        assert "found=" not in output.read_text(encoding="utf-8")
    else:
        assert result.returncode == 0, result.stderr
        assert output.read_text(encoding="utf-8").strip() == expected


def _action_refs(workflow: Path) -> list[str]:
    """Every action and reusable workflow a workflow runs, read from the parsed
    YAML, so text that merely says `uses:` (a CodeQL query suite inside an
    input) is not mistaken for one. Local `./` actions are this repository's."""
    jobs = (yaml.safe_load(workflow.read_text(encoding="utf-8")).get("jobs") or {}).values()
    refs = [job["uses"] for job in jobs if "uses" in job]
    refs += [step["uses"] for _job, step in _steps(workflow) if "uses" in step]
    return [ref for ref in refs if not ref.startswith("./")]


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_every_action_is_pinned_to_a_commit(workflow: Path):
    """A tag can be moved to other code by whoever controls the action's
    repository, and the next run here would run it with this repository's
    tokens. A commit cannot be moved. Dependabot keeps the pins current, and
    the comment says which release each one is, so a pin stays reviewable."""
    text = workflow.read_text(encoding="utf-8")
    # `owner/repo@<40-hex commit>  # vX.Y.Z`, as Dependabot writes and updates them.
    loose = [ref for ref in _action_refs(workflow)
             if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref)
             or not re.search(rf"uses:\s+{re.escape(ref)}\s+#\s+v\d+\.\d+\.\d+\s*$",
                              text, re.M)]

    assert not loose, f"{workflow.name} uses actions by tag: {loose}"


def _flag(args: list[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def test_the_release_publishes_the_chart_at_the_tags_version(tmp_path):
    """The chart is packaged with the tag's version, after the image it names.

    Its appVersion was a number kept by hand in Chart.yaml, and it said 0.64.0
    for five releases: every Helm install ran 0.64.0. decisions.md #137.
    """
    steps = [step for _job, step in _steps(RELEASE)]
    chart = next((s for s in steps if s.get("id") == "chart"), None)
    assert chart is not None, "release.yml does not publish the Helm chart"
    image = next(i for i, s in enumerate(steps)
                 if str(s.get("uses", "")).startswith("docker/build-push-action"))
    version = next(i for i, s in enumerate(steps) if s.get("id") == "version")
    # A chart published before its image fails every install until the image
    # arrives, and for good if the image push then fails.
    assert steps.index(chart) > max(image, version)
    assert chart.get("env") == {
        "VERSION": "${{ steps.version.outputs.number }}",
        "OWNER": "${{ github.repository_owner }}",
        "ACTOR": "${{ github.actor }}",
        "TOKEN": "${{ secrets.GITHUB_TOKEN }}",
    }

    fake = tmp_path / "helm"
    fake.write_text("#!/bin/sh\n"
                    f"printf '%s\\n' \"$*\" >> {tmp_path}/calls\n"
                    f'[ "$1" = registry ] && cat > {tmp_path}/stdin\n'
                    "exit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    result = subprocess.run(
        ["bash", "-e", "-c", chart["run"]], capture_output=True, text=True,
        stdin=subprocess.DEVNULL,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path),
             "VERSION": "1.2.3", "OWNER": "o", "ACTOR": "a", "TOKEN": "t"})
    assert result.returncode == 0, result.stderr

    calls = [line.split() for line in (tmp_path / "calls").read_text(encoding="utf-8").splitlines()]
    package = next(c for c in calls if c[0] == "package")
    assert package[1] == "deploy/helm/stocktake"
    assert _flag(package, "--version") == "1.2.3"
    assert _flag(package, "--app-version") == "1.2.3"
    assert ["push", f"{tmp_path}/stocktake-1.2.3.tgz", "oci://ghcr.io/o/charts"] in calls
    login = next(c for c in calls if c[:2] == ["registry", "login"])
    # The token on stdin, never in the arguments, where a process list shows it.
    assert "t" not in login and (tmp_path / "stdin").read_text(encoding="utf-8") == "t"
    assert calls.index(login) < calls.index(next(c for c in calls if c[0] == "push"))


def _document(workflow: Path) -> dict:
    return yaml.safe_load(workflow.read_text(encoding="utf-8"))


def _writes(permissions) -> list[str]:
    if isinstance(permissions, str):        # `write-all` or `read-all`
        return ["everything"] if permissions == "write-all" else []
    return sorted(scope for scope, level in (permissions or {}).items() if level == "write")


def test_only_the_jobs_that_publish_hold_a_write_token():
    """release.yml gave the whole workflow `contents: write` and `packages:
    write`, so the job that tests a tag held both while it installed and ran
    code no lock pins. docs.yml gave `pages: write` and `id-token: write` to the
    job that installed mkdocs-material at whatever version was newest. A
    workflow that says nothing gets the repository's default, which can be
    write, so each one says."""
    documents = {w.name: _document(w) for w in WORKFLOWS}
    jobs = {(name, job_name): _writes(job.get("permissions"))
            for name, document in documents.items()
            for job_name, job in (document.get("jobs") or {}).items()}

    assert [name for name, document in documents.items() if "permissions" not in document] == []
    assert {name: _writes(d["permissions"]) for name, d in documents.items()
            if _writes(d.get("permissions"))} == {}
    assert {job: scopes for job, scopes in jobs.items() if scopes} == {
        ("ci.yml", "dev"): ["packages"],
        ("codeql.yml", "analyze"): ["security-events"],
        ("docs.yml", "deploy"): ["id-token", "pages"],
        ("release.yml", "publish"): ["contents", "packages"],
    }


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_no_checkout_leaves_the_token_behind(workflow: Path):
    """actions/checkout writes the job's token into .git/config unless told not
    to, where every later step, and everything those steps install, can read
    it. Nothing here pushes."""
    kept = [job for job, step in _steps(workflow)
            if str(step.get("uses", "")).startswith("actions/checkout@")
            and (step.get("with") or {}).get("persist-credentials") is not False]

    assert kept == []


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_what_a_workflow_installs_comes_from_the_lock(workflow: Path):
    """`pip install mkdocs-material` took whatever was newest, in the job whose
    build Pages published. And `uv sync` alone re-resolves a lock that has
    fallen behind pyproject.toml, so a job could run versions nobody reviewed.
    appcore's own suite, run in its own checkout, keeps to appcore's rules."""
    loose = [(job, line.strip()) for job, step in _steps(workflow)
             if not step.get("working-directory")
             for line in str(step.get("run") or "").splitlines()
             if re.search(r"\bpip install\b", line)
             or (re.search(r"\buv sync\b", line) and not re.search(r"--(locked|frozen)\b", line))]

    assert loose == []


# From the FROM lines, as the script reads it: a comment can quote an old base.
SHIPPED_PYTHON = re.search(r"(?m)^\s*FROM\s+(?:--\S+\s+)*\S*/python:(3\.\d+)-slim@",
                           (ROOT / "Dockerfile").read_text(encoding="utf-8")).group(1)
VERSIONS = ROOT / "tools" / "python_versions.py"

# Every Python a workflow uses comes from tools/python_versions.py, which reads
# the Dockerfile's base and requires-python. Written in the workflows by hand,
# the versions went stale each time Dependabot moved the base: 3.12 to 3.14
# left Postgres on 3.12, and 3.14 to 3.15 failed every job on 2026-12-01.


def _outputs(text: str) -> dict:
    return dict(line.split("=", 1) for line in text.splitlines())


def _read_versions(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(VERSIONS), str(root)],
                          capture_output=True, text=True)


def _run_step(steps: list, step_id: str, tmp_path: Path) -> dict:
    """Run a workflow step's script as the runner would, from the repository
    root, and return what it wrote to GITHUB_OUTPUT."""
    step = next((step for step in steps if step.get("id") == step_id), None)
    assert step is not None, f"no step with id {step_id}"
    output = tmp_path / "output"
    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=ROOT, capture_output=True, text=True,
        env={**os.environ, "GITHUB_OUTPUT": str(output),
             "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"})
    assert result.returncode == 0, result.stderr
    return _outputs(output.read_text(encoding="utf-8"))


def test_the_pythons_come_from_the_dockerfile_and_requires_python():
    claim = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"]["requires-python"]
    lowest = int(re.fullmatch(r">=\s*3\.(\d+)", claim.strip()).group(1))

    result = _read_versions(ROOT)

    assert result.returncode == 0, result.stderr
    outputs = _outputs(result.stdout)
    assert (outputs["shipped"], outputs["oldest"]) == (SHIPPED_PYTHON, f"3.{lowest}")
    assert json.loads(outputs["supported"]) == [
        f"3.{minor}" for minor in range(lowest, int(SHIPPED_PYTHON.split(".")[1]) + 1)]


def test_a_comment_quoting_an_old_base_is_not_a_base(tmp_path):
    """Only FROM lines count: a comment about the last bump must not fail
    every job."""
    (tmp_path / "Dockerfile").write_text(
        "# Moved from docker.io/library/python:3.14-slim@sha256:old in December.\n"
        "FROM docker.io/library/python:3.15-slim@sha256:a AS build\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.12"\n',
                                             encoding="utf-8")

    result = _read_versions(tmp_path)

    assert result.returncode == 0, result.stderr
    assert _outputs(result.stdout)["shipped"] == "3.15"


@pytest.mark.parametrize("dockerfile, claim, named", [
    ("FROM docker.io/library/python:3.15-slim@sha256:a AS build\n"
     "FROM docker.io/library/python:3.14-slim@sha256:b AS base\n", ">=3.12", "3.14"),
    ("FROM debian:13-slim@sha256:a\n", ">=3.12", "python:3.X-slim"),
    ("FROM docker.io/library/python:3.15-slim@sha256:a\n", "~=3.12", "requires-python"),
    ("FROM docker.io/library/python:3.11-slim@sha256:a\n", ">=3.12", "3.11"),
], ids=["bases-disagree", "no-python-base", "unreadable-claim", "ships-below-the-claim"])
def test_the_pythons_are_refused_rather_than_guessed(tmp_path, dockerfile, claim, named):
    """A half-read answer would test the wrong interpreter and pass; nothing is
    written to GITHUB_OUTPUT unless the whole answer is known."""
    (tmp_path / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nrequires-python = "{claim}"\n', encoding="utf-8")

    result = _read_versions(tmp_path)

    assert (result.returncode, result.stdout) == (1, "")
    assert named in result.stderr


def test_ci_tests_every_claimed_python_and_postgres_on_the_shipped_one(tmp_path):
    """Kept in step by hand, the Postgres leg stayed on 3.12 when the base moved
    to 3.14, and nothing followed it to 3.15. `tree` reads the versions now, and
    every job that picks one takes it from there."""
    jobs = _document(CI)["jobs"]
    matrix = jobs["test"]["strategy"]["matrix"]
    hostile = [(step.get("with") or {}).get("python-version") for step in jobs["hostile"]["steps"]
               if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")]

    assert jobs["tree"]["outputs"]["python"] == "${{ steps.python.outputs.shipped }}"
    assert jobs["tree"]["outputs"]["oldest"] == "${{ steps.python.outputs.oldest }}"
    assert jobs["tree"]["outputs"]["pythons"] == "${{ steps.python.outputs.supported }}"
    assert _run_step(jobs["tree"]["steps"], "python", tmp_path) == _outputs(
        _read_versions(ROOT).stdout)
    assert matrix["python"] == "${{ fromJSON(needs.tree.outputs.pythons) }}"
    assert [leg["python"] for leg in matrix["include"] if leg.get("backend") == "postgres"] == [
        "${{ needs.tree.outputs.python }}"]
    assert hostile == ["${{ needs.tree.outputs.python }}"]
    # Coverage is measured on one leg, the oldest Python on SQLite.
    assert '"${{ needs.tree.outputs.oldest }}-sqlite"' in "".join(
        str(step.get("run") or "") for step in jobs["test"]["steps"])


def test_a_release_is_tested_on_the_python_it_ships(tmp_path):
    """No version was given, so a release's tests ran on whatever the runner
    had, 3.12, while the image runs the version its base pins."""
    steps = _document(RELEASE)["jobs"]["verify"]["steps"]
    setups = [i for i, step in enumerate(steps)
              if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")]
    reads = next(i for i, step in enumerate(steps) if step.get("id") == "python")

    assert setups and all(
        steps[i]["with"].get("python-version") == "${{ steps.python.outputs.shipped }}"
        and reads < i for i in setups)
    assert _run_step(steps, "python", tmp_path)["shipped"] == SHIPPED_PYTHON


def _strings(node, where: str = ""):
    """Every string in a parsed workflow, with where it is: values, keys and
    `run` scripts alike. Comments are gone by then, as they should be."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield f"{where}.{key}", str(key)
            yield from _strings(value, f"{where}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _strings(value, f"{where}[{i}]")
    elif node is not None:
        yield where, str(node)


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_no_workflow_names_a_python_version_by_hand(workflow: Path):
    """Each one written here went stale the next time Dependabot moved the
    Dockerfile's base, a `run` script's `3.12-sqlite` among them. They come
    from tools/python_versions.py instead."""
    named = [(where, text) for where, text in _strings(_document(workflow))
             if re.search(r"(?<![\w.])3\.1\d(?![\w.])", text)]

    assert named == []


def _pulls_docker_hub_through_the_mirror(step: dict) -> bool:
    """Whether a setup-buildx-action step makes its builder fetch docker.io
    images from mirror.gcr.io, and makes it the builder later steps use: with
    `use: false` they would fall back to the daemon's own."""
    options = step.get("with") or {}
    config = tomllib.loads(str(options.get("buildkitd-config-inline", "")))
    mirrors = config.get("registry", {}).get("docker.io", {}).get("mirrors")
    return mirrors == ["mirror.gcr.io"] and options.get("use", True) is not False


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_every_image_build_pulls_docker_hub_through_the_mirror(workflow: Path):
    """The Dockerfile names Docker Hub's images as docker.io/..., so that
    Dependabot reads Docker Hub's own list of tags. Every build must still
    pull them through mirror.gcr.io: Docker Hub rate-limits the addresses
    GitHub's runners share, and on 2026-10-09 that failed every image job.

    A buildx builder takes the mirror as configuration; the Docker daemon's
    own `docker build` doesn't, so builds go through a mirrored builder."""
    document = _document(workflow)
    for job_name, job in (document.get("jobs") or {}).items():
        steps = job.get("steps") or []
        builders = [i for i, step in enumerate(steps)
                    if str(step.get("uses", "")).startswith("docker/setup-buildx-action@")]
        assert [i for i in builders if not _pulls_docker_hub_through_the_mirror(steps[i])] == [], job_name
        for i, step in enumerate(steps):
            run = str(step.get("run") or "")
            uses = str(step.get("uses", ""))
            # Every other way onto the daemon's own builder, which pulls from
            # Docker Hub itself: `docker build` under its other names, compose
            # and bake, and naming a builder other than the one set up above.
            assert not re.search(r"\bdocker (?:image |builder |compose )?build\b", run), job_name
            assert not re.search(r"\bbake\b|--builder\b", run), job_name
            assert not uses.startswith("docker/bake-action@"), job_name
            assert "builder" not in (step.get("with") or {}), job_name
            if "docker buildx build" in run or uses.startswith("docker/build-push-action@"):
                assert any(b < i for b in builders), f"{job_name}: builds before a mirrored builder exists"


def test_a_release_runs_the_suite_inside_its_image_before_publishing():
    """CI runs the suite inside the image and a release did not, so a tag
    could ship an image whose own test stage failed."""
    jobs = _document(RELEASE)["jobs"]
    in_image = [name for name, job in jobs.items()
                if any("--target test" in str(step.get("run") or "") for step in job["steps"])]
    needs = jobs["publish"]["needs"]

    assert in_image
    assert set(in_image) <= set([needs] if isinstance(needs, str) else needs)


def test_appcore_is_tested_at_the_revision_this_app_pins(tmp_path):
    """The checkout named no revision, so the job tested appcore's main, which
    says nothing about the pin; and nothing waited for it."""
    source = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "tool"]["uv"]["sources"]["appcore"]
    if "path" in source:
        # appcore's Consumers job runs this suite against its own checkout, so
        # there is no pin here to test.
        pytest.skip("appcore is a local checkout, not a pinned revision")
    jobs = _document(ROOT / ".github" / "workflows" / "ci.yml")["jobs"]
    steps = jobs["appcore"]["steps"]
    checkout = next(step["with"] for step in steps
                    if (step.get("with") or {}).get("repository") == "jarrodruggiero/appcore")
    pin = next((step for step in steps if step.get("id") == "pin"), None)
    assert pin is not None, "the appcore job does not read the pin"
    output = tmp_path / "output"

    result = subprocess.run(
        ["bash", "-e", "-c", pin["run"]], cwd=ROOT, capture_output=True, text=True,
        env={**os.environ, "GITHUB_OUTPUT": str(output),
             "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"})

    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == f"rev={source['rev']}\n"
    assert checkout.get("ref") == "${{ steps.pin.outputs.rev }}"
    assert "appcore" in jobs["dev"]["needs"]


# A merge re-runs only what nothing tested: ci.yml's `tree` and `record` jobs.

GATE = "needs.tree.outputs.passed != 'true'"


def test_a_merge_skips_only_what_its_pull_request_passed():
    """Every test job skips on a tree a pull request's run passed, and `record`
    marks a tree passed only once every one of them has. A job left out of
    `record` would be skipped on main after failing in the pull request."""
    jobs = _document(CI)["jobs"]
    gated = {name for name, job in jobs.items() if job.get("if") == GATE}
    upload = next(step["with"] for step in jobs["record"]["steps"]
                  if str(step.get("uses", "")).startswith("actions/upload-artifact@"))

    assert gated == set(jobs) - {"tree", "record", "dev"}
    assert {jobs[name]["needs"] for name in gated} == {"tree"}
    assert set(jobs["record"]["needs"]) == set(jobs["dev"]["needs"]) == gated | {"tree"}
    assert jobs["record"]["if"] == "github.event_name == 'pull_request'"
    assert upload["name"] == "passed-${{ needs.tree.outputs.hash }}"


TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
OURS = {"expired": False, "workflow_run": {"id": 7, "repository_id": 1, "head_repository_id": 1}}


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq stands in for gh's own --jq")
@pytest.mark.parametrize("artifacts, gh_exit, passed", [
    ([OURS], 0, "true"),
    ([], 0, "false"),
    # A fork's pull request runs the workflow as the fork wrote it, which can
    # upload the name without testing anything.
    ([{**OURS, "workflow_run": {**OURS["workflow_run"], "head_repository_id": 2}}], 0, "false"),
    ([{**OURS, "expired": True}], 0, "false"),
    # The lookup failed: everything runs, rather than the run failing.
    ([], 1, "false"),
], ids=["passed", "untested", "fork", "expired", "api-failed"])
def test_a_merge_looks_for_the_run_that_passed_its_tree(tmp_path, artifacts, gh_exit, passed):
    """The lookup's own script, run against a stand-in `gh` as Actions runs it."""
    step = next(step for job, step in _steps(CI) if job == "tree" and step.get("id") == "passed")
    listed = tmp_path / "artifacts.json"
    listed.write_text(json.dumps({"artifacts": artifacts}), encoding="utf-8")
    fake = tmp_path / "gh"
    fake.write_text("#!/bin/sh\n"
                    f"printf '%s\\n' \"$@\" > {tmp_path}/args\n"
                    f"[ {gh_exit} = 0 ] || exit {gh_exit}\n"
                    'while [ $# -gt 0 ]; do [ "$1" = --jq ] && filter=$2; shift; done\n'
                    f'exec jq -r "$filter" {listed}\n', encoding="utf-8")
    fake.chmod(0o755)
    output, summary = tmp_path / "output", tmp_path / "summary"
    output.touch()
    summary.touch()

    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]], capture_output=True, text=True,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output),
             "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_REPOSITORY": "o/r",
             "GITHUB_SERVER_URL": "https://github.com", "TREE": TREE})

    asked = (tmp_path / "args").read_text(encoding="utf-8").splitlines()
    assert result.returncode == 0, result.stderr
    assert f"repos/o/r/actions/artifacts?name=passed-{TREE}" in asked
    assert output.read_text(encoding="utf-8") == f"passed={passed}\n"
    assert ("https://github.com/o/r/actions/runs/7" in summary.read_text(encoding="utf-8")) == (
        passed == "true")


def _decide(condition: str, values: dict, results: dict, cancelled: bool) -> bool:
    """A job's `if:` worked out as Actions works it out, for what ci.yml uses:
    comparisons, `&&`, `||`, `!` (only ever before a call there), success(),
    cancelled() and contains(). Anything else is refused, not guessed at."""
    if not re.search(r"\b(success|failure|cancelled|always)\(", condition):
        condition = f"success() && ({condition})"      # what Actions adds
    calls = {"success": lambda: set(results.values()) == {"success"},
             "cancelled": lambda: cancelled,
             "contains": lambda items, item: item in items}
    names = {**values, "needs.*.result": list(results.values())}
    python = []
    for token in re.finditer(r"\s+|('[^']*')|(==|!=|&&|\|\||!|[(),])|([\w.*]+)|(.)", condition):
        string, operator, name, stray = token.groups()
        assert stray is None, f"no rule for {stray!r} in {condition!r}"
        if string:
            python.append(string)
        elif operator:
            python.append({"&&": "and", "||": "or", "!": "not"}.get(operator, operator))
        elif name:
            python.append(f"calls[{name!r}]" if name in calls else repr(names[name]))
    return bool(eval(" ".join(python), {"__builtins__": {}}, {"calls": calls}))


NEEDS = ["tree", "lint", "appcore", "test", "image", "visual", "hostile"]
GREEN = dict.fromkeys(NEEDS, "success")
SKIPPED = {**dict.fromkeys(NEEDS, "skipped"), "tree": "success"}


@pytest.mark.parametrize("event, passed, results, cancelled, publishes", [
    ("push", "false", GREEN, False, True),
    ("push", "false", {**GREEN, "visual": "failure"}, False, False),
    # A job that ended cancelled, with the run itself not.
    ("push", "false", {**GREEN, "visual": "cancelled"}, False, False),
    ("push", "true", SKIPPED, False, True),
    ("push", "true", SKIPPED, True, False),
    # The check itself failed, so every test job skipped and nothing passed.
    ("push", "", {**SKIPPED, "tree": "failure"}, False, False),
    # A job added later without the skip, which ran and failed.
    ("push", "true", {**SKIPPED, "image": "failure"}, False, False),
    ("pull_request", "false", GREEN, False, False),
], ids=["passed-here", "failed-here", "job-cancelled", "passed-in-its-pull-request", "cancelled",
        "tree-failed", "ran-anyway-and-failed", "pull-request"])
def test_dev_publishes_only_a_tree_that_passed(event, passed, results, cancelled, publishes):
    """A skipped job fails `success()`: that is why a run that skipped the tests
    needs the second half of the condition, and why the second half needs
    `!cancelled()`."""
    dev = _document(CI)["jobs"]["dev"]
    values = {"github.event_name": event, "github.ref": "refs/heads/main",
              "needs.tree.outputs.passed": passed}

    assert set(results) == set(dev["needs"])
    assert _decide(dev["if"], values, results, cancelled) is publishes
