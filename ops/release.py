"""Release on a Docker Compose host, with automatic return to the previous version.

    python ops/release.py deploy IMAGE   # migrate, start, check /readyz and a smoke request
    python ops/release.py rollback       # go back to the version before the current one
    python ops/release.py status

The version in use is saved as APP_IMAGE in .env, so a later `docker compose up` keeps it.

Only api and worker are swapped. The database is not rolled back, so every migration must stay
compatible with the version before it (add first, remove in a later release). Migrations that
succeeded stay applied even when the release fails.

Health is checked once, at release time. A version that fails later is restarted by Compose if it
exits, but is not rolled back: run `rollback` by hand.
"""

import base64
import hashlib
import hmac
import http.client
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = pathlib.Path(os.getenv("RELEASE_STATE", ROOT / "ops/.release.json"))
ENV_FILE = pathlib.Path(os.getenv("RELEASE_ENV_FILE", ROOT / ".env"))
TIMEOUT = float(os.getenv("RELEASE_TIMEOUT", "60"))


def docker(*args: str, image: str | None = None, check: bool = True) -> str:
    env = os.environ | ({"APP_IMAGE": image} if image else {})
    done = subprocess.run(["docker", *args], cwd=ROOT, env=env, text=True, capture_output=True, timeout=300)
    if check and done.returncode:
        raise RuntimeError(f"docker {' '.join(args)}: {done.stderr.strip()[-600:]}")
    return done.stdout.strip() if done.returncode == 0 else ""


def pin(image: str) -> str:
    """A local tag naming these exact bytes, so rollback still works if the original tag moves."""
    if not docker("image", "inspect", "-f", "{{.Id}}", image, check=False):
        docker("pull", image)
    digest = docker("image", "inspect", "-f", "{{.Id}}", image).removeprefix("sha256:")
    name = f"dispute-app:release-{digest[:12]}"
    docker("tag", image, name)
    return name


def running() -> str | None:
    """The version serving now, pinned, whoever started it. None if api is not running."""
    container = docker("compose", "ps", "-q", "api", check=False)
    image = docker("inspect", "-f", "{{.Image}}", container, check=False) if container else ""
    return pin(image) if image else None


def remember(image: str) -> None:
    """Compose reads .env on every command. Without this, the next `up` would go back to the default image."""
    old = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    lines = [line for line in old if not line.startswith("APP_IMAGE=")] + [f"APP_IMAGE={image}"]
    draft = ENV_FILE.with_name(ENV_FILE.name + ".new")
    draft.touch(mode=0o600)
    draft.write_text("\n".join(lines) + "\n")
    draft.replace(ENV_FILE)


def token() -> str:
    def part(value: dict) -> bytes:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=")

    body = part({"alg": "HS256", "typ": "JWT"}) + b"." + part(
        {"sub": "release-check", "name": "Release check", "role": "viewer", "exp": int(time.time()) + 300}
    )
    sig = hmac.new(os.environ["AUTH_JWT_SECRET"].encode(), body, hashlib.sha256).digest()
    return (body + b"." + base64.urlsafe_b64encode(sig).rstrip(b"=")).decode()


def get(path: str, auth: bool = False) -> int:
    request = urllib.request.Request(f"http://127.0.0.1:{os.getenv('API_PORT', '8000')}{path}")
    if auth:
        request.add_header("Authorization", f"Bearer {token()}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (OSError, http.client.HTTPException):
        return 0


def problem() -> str | None:
    """None when the running version is healthy, otherwise what failed."""
    end = time.monotonic() + TIMEOUT
    while (status := get("/readyz")) != 200:
        if time.monotonic() > end:
            return f"/readyz gave {status or 'no answer'} for {TIMEOUT:.0f}s"
        time.sleep(1)
    if (status := get("/v1/cases?limit=1", auth=True)) != 200:
        return f"smoke request GET /v1/cases gave {status}"
    time.sleep(3)  # long enough for a worker that crashes on start to show it
    worker = docker("compose", "ps", "-q", "worker")
    if not worker or docker("inspect", "-f", "{{.State.Running}} {{.RestartCount}}", worker) != "true 0":
        return "the worker is not running cleanly"
    return None


def start(image: str) -> str | None:
    try:
        docker("compose", "run", "--rm", "migrate", image=image)
        docker("compose", "up", "-d", "--no-deps", "--no-build", "--force-recreate", "api", "worker", image=image)
        return problem()
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        return str(error)


def deploy(image: str) -> int:
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    current = running() or state.get("current")
    new = pin(image)
    docker("compose", "up", "-d", "--wait", "db", image=new)
    failure = start(new)
    if failure is None:
        STATE.write_text(json.dumps({"current": new, "previous": current if current != new else state.get("previous")}))
        remember(new)
        print(f"released {image} as {new}")
        return 0
    print(f"FAILED {image}: {failure}", file=sys.stderr)
    if not current:
        docker("compose", "stop", "api", "worker", image=new)
        print("no earlier version to return to; stopped api and worker", file=sys.stderr)
        return 1
    remember(current)
    # Return without migrating: the old image must run on the newer schema.
    try:
        docker("compose", "up", "-d", "--no-deps", "--no-build", "--force-recreate", "api", "worker", image=current)
        again = problem()
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"rollback to {current} failed, check api and worker by hand: {error}", file=sys.stderr)
        return 2
    print(f"returned to {current}" + (f", but it is unhealthy too: {again}" if again else ""), file=sys.stderr)
    return 2 if again else 1


def main(argv: list[str]) -> int:
    if "AUTH_JWT_SECRET" not in os.environ:
        sys.exit("set AUTH_JWT_SECRET (the same value the stack uses)")
    match argv:
        case ["deploy", image]:
            return deploy(image)
        case ["rollback"]:
            previous = json.loads(STATE.read_text()).get("previous") if STATE.exists() else None
            if not previous:
                sys.exit("nothing to roll back to")
            return deploy(previous)
        case ["status"]:
            print(STATE.read_text() if STATE.exists() else "no release recorded")
            return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
