"""Choose a common engine source and build unpublished versions only on PRs."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from hashlib import sha256
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENGINE = "82465cb93e3143cb4a0d6cc74e31e8248202b3de"
GRAMMERS = "52cb7034be37b3f346738eb0bba898f901372ad9"
MODULES = "5cbb48762d58bd52ef9663de4187ab452f2cc24e"
ROOT = Path(__file__).resolve().parents[1]
WHEELS = ROOT / "wheelhouse"


def build(source, version):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=source, text=True).strip()

    # The remote and the pinned .gitmodules file allow only the reviewed HTTPS fork.
    git("init", "-q")
    git("remote", "add", "origin", "https://github.com/tangyoha/tmd-grammers.git")
    git("fetch", "--no-tags", "--depth=1", "origin", ENGINE)
    git("checkout", "--detach", "FETCH_HEAD")
    if (
        git("rev-parse", "HEAD") != ENGINE
        or git("rev-parse", "HEAD:.gitmodules") != MODULES
        or git("rev-parse", "HEAD:third_party/grammers") != GRAMMERS
        or tomllib.loads((source / "pyproject.toml").read_text("utf-8"))["project"][
            "version"
        ]
        != version
    ):
        raise RuntimeError("Unreviewed engine source or version")
    git("submodule", "update", "--init", "--recursive")
    if git("-C", "third_party/grammers", "rev-parse", "HEAD") != GRAMMERS:
        raise RuntimeError("Unreviewed Grammers checkout")

    def run(*args):
        subprocess.run(args, cwd=source, check=True)

    run(
        "rustup",
        "toolchain",
        "install",
        os.environ["RUSTUP_TOOLCHAIN"],
        "--profile",
        "minimal",
        "--no-self-update",
    )
    run(sys.executable, "-m", "pip", "install", "-r", "ci/build-requirements.txt")
    run(sys.executable, "tools/ci.py", "build")
    (wheel,) = (source / "dist").glob("*.whl")
    if wheel.is_symlink() or not re.fullmatch(
        rf"tmd_grammers-{re.escape(version)}-py3-none-[A-Za-z0-9_]+[.]whl", wheel.name
    ):
        raise RuntimeError("Unexpected candidate wheel")
    digest = sha256(wheel.read_bytes()).hexdigest()
    WHEELS.mkdir()
    shutil.copyfile(wheel, WHEELS / wheel.name)
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
        print(f"ENGINE_WHEEL={wheel.name}", file=output)
        print(f"ENGINE_SHA256={digest}", file=output)


# Keep in sync with the five audited platforms in tmd-grammers/tools/check_grammers.py.
PLATFORMS = (
    "win_amd64",
    "manylinux_2_28_x86_64",
    "manylinux_2_28_aarch64",
    "macosx_11_0_x86_64",
    "macosx_11_0_arm64",
)


class _Pending(Exception):
    """The version endpoint and the installer index can update at different times."""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def metadata(url, accept, label, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _Pending(f"Time limit reached before checking {label}")
    try:
        request = Request(url, headers={"Accept": accept})
        with build_opener(_NoRedirects).open(request, timeout=min(15, remaining)) as response:
            if response.status != 200:
                raise RuntimeError(f"Unexpected status from {label}")
            result = json.load(response)
    except HTTPError as exc:
        exc.close()
        if exc.code == 404:
            return None
        reason = f"{label} returned HTTP {exc.code}"
        if exc.code in (408, 429) or 500 <= exc.code < 600:
            raise _Pending(reason) from None
        raise RuntimeError(reason) from None
    except (OSError, HTTPException) as exc:
        raise _Pending(f"{label} unavailable ({type(exc).__name__})") from None
    except ValueError:
        raise RuntimeError(f"Invalid JSON from {label}") from None
    if not isinstance(result, dict):
        raise RuntimeError(f"Invalid response from {label}")
    return result


def wheel_hashes(rows, field, names):
    if not isinstance(rows, list):
        raise RuntimeError("Invalid PyPI file list")
    hashes = {}
    for row in rows:
        name = row["filename"]
        if name not in names:
            continue
        if name in hashes or row["yanked"] is not False:
            raise RuntimeError(f"Duplicate or withdrawn wheel: {name}")
        digest = row[field]["sha256"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise RuntimeError(f"Invalid PyPI SHA-256 for {name}")
        hashes[name] = digest
    return hashes


def select_source(version, *, pull_request):
    """Choose once for every runner. Never fall back after seeing any part of a release."""
    prefix = f"tmd_grammers-{version}-"
    names = {f"{prefix}py3-none-{tag}.whl" for tag in PLATFORMS}
    seen = False
    deadline = time.monotonic() + 200
    for delay in (2, 4, 8, 16, 32, 60, 0):
        try:
            release = metadata(
                f"https://pypi.org/pypi/tmd-grammers/{version}/json",
                "application/json", "PyPI release", deadline,
            )
            published = {}
            if release is not None:
                seen = True
                info = release["info"]
                if info["name"] != "tmd-grammers" or info["version"] != version or info.get("yanked"):
                    raise RuntimeError("Unexpected or withdrawn tmd-grammers release")
                published = wheel_hashes(release["urls"], "digests", names)
            index = metadata(
                "https://pypi.org/simple/tmd-grammers/",
                "application/vnd.pypi.simple.v1+json", "PyPI index", deadline,
            )
            if index is None:
                raise _Pending("PyPI project index missing")
            if index["name"] != "tmd-grammers" or not isinstance(index["versions"], list):
                raise RuntimeError("Unexpected PyPI project index")
            indexed = wheel_hashes(index["files"], "hashes", names)
            if version in index["versions"] or any(
                row["filename"].startswith(prefix) for row in index["files"]
            ):
                seen = True
            if pull_request and not seen:
                return "candidate"
            for name in published.keys() & indexed.keys():
                if published[name] != indexed[name]:
                    raise RuntimeError(f"PyPI SHA-256 mismatch for {name}")
            missing = names - (published.keys() & indexed.keys())
            if not missing:
                return "pypi"
            raise _Pending("Not ready on both PyPI endpoints: " + ", ".join(sorted(missing)))
        except (AttributeError, KeyError, TypeError):
            raise RuntimeError("Malformed tmd-grammers metadata") from None
        except _Pending as exc:
            if not delay or time.monotonic() + delay >= deadline:
                raise RuntimeError(f"PyPI preflight failed: {exc}") from None
            print(f"{exc}. Retrying in {delay}s", flush=True)
            time.sleep(delay)


def pinned_version():
    pin = (ROOT / "requirements/engine.txt").read_text("utf-8").strip()
    match = re.fullmatch(r"tmd-grammers==([0-9]+\.[0-9]+\.[0-9]+)", pin)
    if not match:
        raise RuntimeError("Expected one exact engine pin")
    return match[1]


def prepare():
    source = os.environ.get("ENGINE_SOURCE")
    if source == "pypi":
        print("Installing the verified public version of tmd-grammers")
        return
    if source != "candidate" or os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        raise SystemExit("Invalid engine source for this event")
    with tempfile.TemporaryDirectory() as source_dir:
        build(Path(source_dir), pinned_version())


def check():
    (wheel,) = WHEELS.glob("*.whl")
    if (
        wheel.is_symlink()
        or wheel.name != os.environ["ENGINE_WHEEL"]
        or sha256(wheel.read_bytes()).hexdigest() != os.environ["ENGINE_SHA256"]
    ):
        raise RuntimeError("The candidate wheel changed after the build")


if __name__ == "__main__":
    event = os.environ.get("GITHUB_EVENT_NAME")
    if sys.argv[1:] == ["--select"]:
        version = pinned_version()
        source = select_source(version, pull_request=event == "pull_request")
        print(f"Selected {source} for tmd-grammers {version} on all platforms")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"source={source}", file=output)
    elif sys.argv[1:] == ["--check"]:
        if event != "pull_request" or os.environ.get("ENGINE_SOURCE") != "candidate":
            raise SystemExit("Candidate wheels are restricted to pull requests")
        check()
    elif not sys.argv[1:]:
        prepare()
    else:
        raise SystemExit("Unexpected argument")
