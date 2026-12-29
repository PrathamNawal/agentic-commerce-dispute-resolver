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
    monkeypatch.setattr(release, "ENV_FILE", tmp_path / ".env")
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


def test_a_release_survives_later_compose_commands_and_the_first_one_can_be_undone(tmp_path, monkeypatch):
    state, env = tmp_path / "state.json", tmp_path / ".env"
    env.write_text("AUTH_JWT_SECRET=keep\nAPP_IMAGE=stale\n")
    env.chmod(0o600)
    monkeypatch.setattr(release, "STATE", state)
    monkeypatch.setattr(release, "ENV_FILE", env)
    monkeypatch.setattr(release, "docker", lambda *a, **k: "")
    monkeypatch.setattr(release, "pin", lambda image: image)
    monkeypatch.setattr(release, "running", lambda: "started-by-hand")
    monkeypatch.setattr(release, "start", lambda image: None)
    assert release.deploy("new") == 0
    assert env.read_text() == "AUTH_JWT_SECRET=keep\nAPP_IMAGE=new\n" and env.stat().st_mode & 0o777 == 0o600
    assert '"previous": "started-by-hand"' in state.read_text()

    monkeypatch.setattr(release, "running", lambda: "new")
    monkeypatch.setattr(release, "start", lambda image: "/readyz gave 503")
    monkeypatch.setattr(release, "problem", lambda: None)
    assert release.deploy("bad") == 1
    assert "APP_IMAGE=new\n" in env.read_text()
