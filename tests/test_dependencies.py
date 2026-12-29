"""The image must install exact versions of everything: on 2026-12-29 an unpinned
indirect package (pyarrow) made the deployed version impossible to rebuild."""

import re


def _pins(path: str) -> dict[str, str]:
    lines = [line.split("#")[0].strip() for line in open(path)]
    names = [re.split(r"==", line) for line in lines if line and not line.startswith("-")]
    assert all(len(n) == 2 for n in names), f"{path}: every line must be name==version"
    return {re.sub(r"[-_.]+", "-", re.sub(r"\[.*\]", "", n)).lower(): v for n, v in names}


def test_the_lock_matches_the_requirements():
    """Fails when requirements.txt changed without `make lock`."""
    wanted, locked = _pins("requirements.txt"), _pins("requirements.lock")
    locked["torch"] = locked["torch"].removesuffix("+cpu")
    assert {name: locked.get(name) for name in wanted} == wanted
    assert len(locked) > 2 * len(wanted), "the indirect packages must be locked too"


def test_the_image_and_ci_install_only_the_lock():
    dockerfile = open("Dockerfile").read()
    assert "--no-deps -r requirements.lock" in dockerfile and "pip check" in dockerfile
    assert "requirements.txt" not in dockerfile
    assert re.search(r"^FROM python:3\.11-slim@sha256:[0-9a-f]{64}$", dockerfile, re.M)
    for workflow in ("ci", "eval"):
        text = open(f".github/workflows/{workflow}.yml").read()
        assert "pip install --no-deps -r requirements.lock" in text
