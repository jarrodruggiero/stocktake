"""The Pythons this app is tested on, as GitHub Actions outputs.

    python3 tools/python_versions.py >> "$GITHUB_OUTPUT"

    shipped=3.15
    oldest=3.12
    supported=["3.12", "3.13", "3.14", "3.15"]

The Dockerfile's `python:3.X-slim` base is the one place the shipped version is
written: Dependabot moves it, and the workflows read it from here instead of
naming it themselves. Each version they named went stale the next time the base
moved, and on 2026-12-01 a move to 3.15 failed every job on that alone.
`supported` is every minor version from pyproject.toml's requires-python up to
the shipped one, which is what CI's test matrix runs.

Standard library only: the runner's own python3 runs it, before anything is
installed. Nothing is printed unless the whole answer is known, so a half-read
one never reaches GITHUB_OUTPUT.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path


def shipped(dockerfile: str) -> int:
    """The minor version of the image's Python, from its FROM lines only: a
    comment quoting an old base is not a base. Every stage built on a python
    base has to agree, or the tests would run on one and the image ship the
    other."""
    found = sorted(set(re.findall(r"(?m)^\s*FROM\s+(?:--\S+\s+)*\S*/python:3\.(\d+)-slim@",
                                  dockerfile)), key=int)
    if len(found) != 1:
        named = ", ".join(f"3.{minor}" for minor in found) or "none"
        sys.exit(f"Dockerfile: expected one python:3.X-slim base, found {named}")
    return int(found[0])


def lowest(claim: str) -> int:
    """The oldest minor version requires-python allows, from a `>=3.X` claim."""
    match = re.fullmatch(r">=\s*3\.(\d+)", claim.strip())
    if not match:
        sys.exit(f"pyproject.toml: requires-python {claim!r} is not of the form '>=3.X'")
    return int(match.group(1))


def main(root: Path) -> None:
    top = shipped((root / "Dockerfile").read_text(encoding="utf-8"))
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    low = lowest(pyproject["project"]["requires-python"])
    if top < low:
        sys.exit(f"Dockerfile ships 3.{top}, below requires-python's 3.{low}")
    print(f"shipped=3.{top}")
    print(f"oldest=3.{low}")
    print("supported=" + json.dumps([f"3.{minor}" for minor in range(low, top + 1)]))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
