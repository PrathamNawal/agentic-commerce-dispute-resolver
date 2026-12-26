"""Release and rollback on a real local Docker. Run with OPS_DOCKER=1; behind a proxy also set CA_BUNDLE."""

import json
import os
import pathlib
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(os.getenv("OPS_DOCKER") != "1", reason="set OPS_DOCKER=1 to use Docker")
ROOT = pathlib.Path(__file__).parents[2]
IMAGES = {name: f"dispute-app:s4test-{name}" for name in ("base", "good", "good2", "ready", "smoke", "worker")}


def run(*args, env=None, check=True):
    return subprocess.run(args, cwd=ROOT, env=env, check=check, capture_output=True, text=True, timeout=600)


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    proxy = []
    if ca := os.getenv("CA_BUNDLE"):
        proxy = ["--network", "host", "--build-arg", "HTTPS_PROXY", "--secret", f"id=ca,src={ca}"]
    env = os.environ | {
        "COMPOSE_PROJECT_NAME": "s4rel", "API_PORT": "8040", "AUTH_JWT_SECRET": "release-test-secret-not-real-000000",
        "RELEASE_STATE": str(tmp_path_factory.mktemp("s4") / "state.json"), "RELEASE_TIMEOUT": "20",
        "RELEASE_ENV_FILE": str(tmp_path_factory.mktemp("s4env") / ".env"),
    }
    try:
        run("docker", "build", *proxy, "-t", IMAGES["base"], ".")
        for name in ("good", "good2", "ready", "smoke", "worker"):
            bad = "" if name.startswith("good") else name
            run("docker", "build", "--build-arg", f"STANDIN_BAD={bad}", "--label", f"s4={name}",
                "-t", IMAGES[name], "tests/ops/standin")
        yield env
    finally:
        run("docker", "compose", "down", "-v", env=env, check=False)
        # Only the test images (release tags share their ids); other dispute-app images on this host stay.
        pinned = run("docker", "images", "-q", "--filter", "reference=dispute-app:s4test-*", check=False).stdout.split()
        if pinned:
            run("docker", "rmi", "-f", *set(pinned), check=False)


def release(env, *args):
    done = run(sys.executable, "ops/release.py", *args, env=env, check=False)
    state = pathlib.Path(env["RELEASE_STATE"])
    return done, json.loads(state.read_text()) if state.exists() else {}


def running_label(env):
    container = run("docker", "compose", "ps", "-q", "api", env=env).stdout.strip()
    return run("docker", "inspect", "-f", '{{index .Config.Labels "s4"}}', container).stdout.strip()


def test_image_is_non_root_and_has_a_healthcheck(stack):
    out = run("docker", "image", "inspect", "-f", "{{.Config.User}} {{.Config.Healthcheck}}", IMAGES["base"]).stdout
    assert out.startswith("10001 ") and "healthz" in out
    assert "ccr" not in run("docker", "history", "--no-trunc", IMAGES["base"]).stdout


def test_bad_releases_return_to_the_previous_version(stack):
    done, _ = release(stack, "deploy", IMAGES["ready"])  # first release is bad: nothing to return to
    assert done.returncode == 1 and "no earlier version" in done.stderr

    done, first = release(stack, "deploy", IMAGES["good"])
    assert done.returncode == 0, done.stderr

    for bad, why in (("ready", "/readyz gave 503"), ("smoke", "smoke request"), ("worker", "worker")):
        done, state = release(stack, "deploy", IMAGES[bad])
        assert done.returncode == 1 and why in done.stderr and "returned to" in done.stderr, done.stderr
        assert state == first and running_label(stack) == "good"

    done, _ = release(stack, "deploy", IMAGES["good2"])
    assert done.returncode == 0 and running_label(stack) == "good2"
    done, state = release(stack, "rollback")  # the manual command
    assert done.returncode == 0 and running_label(stack) == "good" and state["current"] == first["current"]
