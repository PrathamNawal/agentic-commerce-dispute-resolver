"""Release logic that needs no Docker."""

import http.client
import os
import pathlib
import re
import subprocess

import pytest

from ops import release

ROOT = pathlib.Path(__file__).parents[2]


def test_release_workflow_signing_secret_is_accepted_by_the_api(tmp_path, monkeypatch):
    config = pytest.importorskip("service.config")
    text = (ROOT / ".github/workflows/release.yml").read_text()
    env = tmp_path / "env"
    env.touch()
    if fixed := re.search(r"^\s*AUTH_JWT_SECRET: (\S+)", text, re.M):
        secret = fixed[1]
    else:
        line = re.search(r"run: (.*AUTH_JWT_SECRET=.*)", text)[1]
        subprocess.run(["bash", "-c", line], check=True, env=os.environ | {"GITHUB_ENV": str(env)})
        secret = env.read_text().strip().split("=", 1)[1]
    monkeypatch.setenv("AUTH_JWT_SECRET", secret)
    assert config.jwt_secret() == secret


def test_a_failure_during_rollback_is_reported_not_raised(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state.json"
    state.write_text('{"current": "old", "previous": null}')

    def docker(*args, image=None, check=True):
        if "up" in args and image == "old":
            raise RuntimeError("daemon went away")
        return ""

    monkeypatch.setattr(release, "STATE", state)
    monkeypatch.setattr(release, "docker", docker)
    monkeypatch.setattr(release, "pin", lambda image: image)
    monkeypatch.setattr(release, "start", lambda image: "/readyz gave 503")
    assert release.deploy("new") == 2
    assert "rollback to old failed" in capsys.readouterr().err
    assert "old" in state.read_text()


def test_a_garbled_answer_counts_as_no_answer(monkeypatch):
    def garbled(*args, **kwargs):
        raise http.client.BadStatusLine("nonsense")

    monkeypatch.setattr(release.urllib.request, "urlopen", garbled)
    assert release.get("/readyz") == 0
