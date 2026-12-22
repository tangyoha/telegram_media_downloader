"""Build a pinned wheel for PRs before the engine's first PyPI upload."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

ENGINE = "fff7bd74505dc2ee13eb647c2627868a070efe3f"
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


def prepare():
    pin = (ROOT / "requirements-rust.txt").read_text("utf-8").strip()
    match = re.fullmatch(r"tmd-grammers==([0-9]+\.[0-9]+\.[0-9]+)", pin)
    if not match:
        raise RuntimeError("Expected one exact engine pin")
    version = match[1]
    try:
        with urlopen(
            f"https://pypi.org/pypi/tmd-grammers/{version}/json", timeout=30
        ) as response:
            if response.status != 200:
                raise RuntimeError("Unexpected PyPI response")
            return
    except HTTPError as error:
        if error.code != 404:
            raise
    with tempfile.TemporaryDirectory() as source:
        build(Path(source), version)


def check():
    (wheel,) = WHEELS.glob("*.whl")
    if (
        wheel.is_symlink()
        or wheel.name != os.environ["ENGINE_WHEEL"]
        or sha256(wheel.read_bytes()).hexdigest() != os.environ["ENGINE_SHA256"]
    ):
        raise RuntimeError("The candidate wheel changed after the build")


if __name__ == "__main__":
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        raise SystemExit("Candidate wheels are restricted to pull requests")
    if sys.argv[1:] == ["--check"]:
        check()
    elif not sys.argv[1:]:
        prepare()
    else:
        raise SystemExit("Unexpected argument")
