"""Verify one locally loaded image using disposable, labelled volumes only."""

import argparse
import hashlib
import json
import os
import socket
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import zipfile

if __package__:
    from .web_smoke import Browser
else:
    from web_smoke import Browser


ROOT = Path(__file__).resolve().parents[1]
INSPECT = """
import os
from pathlib import Path
assert not any(Path(p).exists() for p in ("config.yaml","data.yaml","bot.yaml",".env",".git",".venv","wheelhouse"))
assert all(not list(Path("/app").rglob(pattern)) for pattern in ("*.session*", "*.dpapi", "*.vault", "*.db", "*.key"))
assert os.environ.get("TMD_KEY_FILE") == "/keys/profile.key"
assert os.environ["TMD_PROFILE_DIR"] == "/state/profile"
assert os.access("rclone/rclone",os.X_OK)
assert not Path("/keys/profile.key").exists()
import hashlib
from importlib.metadata import distribution
worker = distribution("tmd-grammers").locate_file("tmd_grammers/_bin/tdl-rust")
print(hashlib.sha256(worker.read_bytes()).hexdigest())
"""
CHECK = """
import os
from pathlib import Path
key = Path("/keys/tmd-runtime-check/probe.key")
data = Path("/state/tmd-runtime-check/probe.vault")
assert len(key.read_bytes()) == 32
assert not (b"TMD storage self-test v1" in data.read_bytes())
assert data.read_bytes().startswith(b"TMD-V1")
for path in (key, data, key.parent, data.parent, Path("/keys"), Path("/state"), Path("/app/sessions")):
    assert path.stat().st_mode & 0o077 == 0
assert Path("/app/sessions/tmd-runtime-check/probe.db").is_file()
assert Path("/app/downloads/tmd-runtime-check/Unicode 测试").is_dir()
"""


RCLONE = """
import asyncio, os, secrets, subprocess, tempfile
from pathlib import Path
from zipfile import ZipFile
from module.cloud_drive import CloudDrive, CloudDriveConfig

async def smoke():
    with tempfile.TemporaryDirectory() as folder:
        base=Path(folder)
        config=base/"rclone.conf"
        source=base/"shares"/"downloads"
        remote=base/"remote"
        source.mkdir(parents=True)
        remote.mkdir()
        config.write_text(
            f"[aliaslocal]\\ntype = alias\\nremote = {source}\\n"
            f"[merged]\\ntype = union\\nupstreams = {source} {remote}\\n"
            f"[chunks]\\ntype = chunker\\nremote = {source}\\n"
            f"[chunkbackup]\\ntype = chunker\\nremote = {remote}\\n"
            f"[split]\\ntype = chunker\\nremote = {remote}\\nchunk_size = 128k\\nhash_type = sha1\\n"
            f"[hashed]\\ntype = hasher\\nremote = {remote}\\n"
            f"[backup]\\ntype = alias\\nremote = {remote}\\n"
            "[nested]\\ntype = hasher\\nremote = backup:\\n"
            "[same]\\ntype = hasher\\nremote = aliaslocal:\\n"
        )
        os.environ["RCLONE_CONFIG"]=str(config)
        cfg=CloudDriveConfig(enable_upload_file=True,remote_dir=str(remote))
        original=source/"title & 测试.bin"
        copy=remote/original.name
        async def upload():
            return await CloudDrive.upload_file(cfg, str(source), str(original))
        original.write_bytes(b"first")
        alias=base/"alias"
        alias.symlink_to(source,target_is_directory=True)
        cfg.after_upload_file_delete=True
        for dest in (str(source),str(alias),"aliaslocal:","merged:","chunks:","same:"):
            cfg.remote_dir=dest
            assert not await upload(), dest
            assert original.read_bytes()==b"first"
        cfg.remote_dir=str(remote)
        os.environ["RCLONE_DRY_RUN"]="true"
        for zipped in (False,True):
            cfg.before_upload_file_zip=zipped
            assert not await upload()
            assert original.read_bytes()==b"first" and not any(remote.iterdir())
        del os.environ["RCLONE_DRY_RUN"]
        cfg.before_upload_file_zip=False
        cfg.after_upload_file_delete=False
        assert await upload()
        assert copy.read_bytes()==original.read_bytes()==b"first"
        assert await upload()
        cfg.before_upload_file_zip=True
        sibling=original.with_suffix(".zip")
        sibling.write_bytes(b"local archive")
        assert await upload()
        assert await upload()
        with ZipFile(remote/sibling.name) as archive:
            assert archive.namelist()==[original.name]
            assert archive.read(original.name)==original.read_bytes()==b"first"
        assert sibling.read_bytes()==b"local archive"
        cfg.before_upload_file_zip=False
        cfg.after_upload_file_delete=True
        original.write_bytes(b"other")
        assert not await upload()
        assert copy.read_bytes()==b"first" and original.read_bytes()==b"other"
        original=source/"next.bin"
        original.write_bytes(b"next")
        assert await upload() and not original.exists()
        assert (remote/original.name).read_bytes()==b"next"
        assert cfg.total_upload_success_file_count==5
        for dest,zipped in (("hashed",False),("hashed",True),("nested",False)):
            cfg.remote_dir=dest+":"
            original=source/f"{dest}-{zipped}.bin"
            original.write_bytes(b"independent")
            cfg.before_upload_file_zip=zipped
            cfg.after_upload_file_delete=False
            assert await upload() and await upload()
            assert original.read_bytes()==b"independent"
            cfg.after_upload_file_delete=True
            assert await upload() and not original.exists()
            if zipped:
                with ZipFile(remote/original.with_suffix(".zip").name) as archive:
                    assert archive.read(original.name)==b"independent"
            else:
                assert (remote/original.name).read_bytes()==b"independent"
        cfg.before_upload_file_zip=False
        cfg.remote_dir="chunkbackup:"
        original=source/"small.bin"
        original.write_bytes(b"12345678")
        assert await upload() and not original.exists()
        assert (remote/original.name).read_bytes()==b"12345678"
        cfg.remote_dir="split:"
        payload=b"0123456789abcdefg"*10000
        for cleanup in (False,True):
            cfg.after_upload_file_delete=cleanup
            original=source/f"split-{cleanup}.bin"
            original.write_bytes(payload)
            assert await upload() and original.exists() == (not cleanup)
            if not cleanup:
                assert await upload() and original.read_bytes()==payload
            assert subprocess.check_output(["rclone","cat","split:/"+original.name])==payload
        # The index still reports the original SHA-1 after same-size corruption.
        original=source/"split-False.bin"
        part=remote/(original.name+".rclone_chunk.002")
        saved=part.read_bytes()
        part.write_bytes(b"x"*len(saved))
        for cleanup in (False,True):
            cfg.after_upload_file_delete=cleanup
            assert not await upload() and original.read_bytes()==payload
        part.write_bytes(saved)
        assert await upload() and not original.exists()
        assert subprocess.check_output(["rclone","cat","split:/"+original.name])==payload

        # Resolve named upstreams, and validate bytes even if the index
        # has only the default MD5 or lies about a custom chunk layout.
        (base/"union-a").mkdir()
        (base/"union-b").mkdir()
        with config.open("a") as stream:
            stream.write(
                f"[storeA]\\ntype = alias\\nremote = {base}/union-a\\n"
                f"[storeB]\\ntype = alias\\nremote = {base}/union-b\\n"
                "[viaunion]\\ntype = union\\nupstreams = storeA: storeB:\\n"
                "[viachunk]\\ntype = chunker\\nremote = backup:\\nchunk_size = 128k\\nhash_type = sha1\\n"
                f"[defaultsplit]\\ntype = chunker\\nremote = {remote}\\nchunk_size = 128k\\n"
                f"[cloud-disk]\\ntype = chunker\\nremote = {remote}\\nchunk_size = 128k\\n"
                f"[cloud.disk]\\ntype = chunker\\nremote = {remote}\\nchunk_size = 128k\\n"
                f"[customsplit]\\ntype = chunker\\nremote = {remote}\\nchunk_size = 128k\\nhash_type = sha1\\nname_format = *.part.###\\n"
            )
        payload=b"abcdefghij"*25000
        defaults=("defaultsplit","cloud-disk","cloud.disk")
        for dest in ("viaunion","viachunk","customsplit",*defaults):
            cfg.remote_dir=dest+":"
            cfg.after_upload_file_delete=False
            original=source/(dest+".bin")
            original.write_bytes(payload)
            assert await upload() and await upload(), dest
            assert original.read_bytes()==payload
            assert subprocess.check_output(["rclone","cat",dest+":/"+original.name])==payload
            if dest=="customsplit" or dest in defaults:
                suffix=".part.002" if dest=="customsplit" else ".rclone_chunk.002"
                part=remote/(original.name+suffix)
                saved=part.read_bytes()
                part.write_bytes(b"x"*len(saved))
                assert not await upload() and original.read_bytes()==payload, dest
                part.write_bytes(saved)
            if dest in defaults:
                # config show still reports the old layout after an override.
                for n in (1,2):
                    old=remote/(original.name+f".rclone_chunk.{n:03}")
                    new=remote/(original.name+f".part.{n:03}")
                    new.write_bytes(b"x"*old.stat().st_size)
                for key in (f"RCLONE_CONFIG_{dest.upper()}_NAME_FORMAT","RCLONE_CHUNKER_NAME_FORMAT"):
                    os.environ[key]="*.part.###"
                    try:
                        actual=subprocess.check_output(["rclone","cat",dest+":/"+original.name])
                        assert actual==b"x"*len(payload),key
                        for cleanup in (False,True):
                            cfg.after_upload_file_delete=cleanup
                            assert not await upload() and original.read_bytes()==payload,key
                    finally:
                        del os.environ[key]
            cfg.after_upload_file_delete=True
            if dest=="customsplit":
                assert not await upload() and original.read_bytes()==payload
            else:
                assert await upload() and not original.exists(), dest
                assert subprocess.check_output(["rclone","cat",dest+":/"+original.name])==payload

        # A resolved alias can hide a conflicting declared cloud type.
        for dest in ("redirect","redirect-disk","redirect.disk"):
            with config.open("a") as stream:
                stream.write(f"[{dest}]\\ntype = drive\\n")
            prefix=f"RCLONE_CONFIG_{dest.upper()}_"
            os.environ[prefix+"TYPE"]="alias"
            os.environ[prefix+"REMOTE"]=str(remote)
            try:
                cfg.remote_dir=dest+":"
                original=source/(dest+".bin")
                original.write_bytes(payload)
                assert not await upload() and original.read_bytes()==payload,dest
            finally:
                del os.environ[prefix+"TYPE"]
                del os.environ[prefix+"REMOTE"]

        # The same directory can also be exposed over a network filesystem.
        password=secrets.token_hex(24)
        encoded=subprocess.check_output(["rclone","obscure","-"],input=password,text=True)
        with config.open("a") as stream:
            stream.write(f"[self]\\ntype = sftp\\nhost = 127.0.0.1\\nport = 23804\\nuser = test\\npass = {encoded.strip()}\\n")
        with subprocess.Popen([
            "rclone","serve","sftp",str(source.parent),"--user","test","--pass",password,
            "--dir-cache-time","0s","--addr","127.0.0.1:23804",
        ]) as server:
            try:
                async with asyncio.timeout(30):
                    while server.poll() is None:
                        ready=subprocess.run([
                            "rclone","lsd","self:","--retries","1","--low-level-retries","1",
                        ],capture_output=True,timeout=5)
                        if ready.returncode==0:
                            break
                        await asyncio.sleep(0.1)
                    else:
                        raise RuntimeError("Local SFTP server stopped")
                original=source/"report.bin"
                existing=source.parent/"existing"/original.name
                existing.parent.mkdir()
                existing.write_bytes(b"original")
                original.write_bytes(b"original")
                for dest in ("self:/downloads","self:/existing"):
                    cfg.remote_dir=dest
                    assert not await upload(), dest
                    assert original.read_bytes()==existing.read_bytes()==b"original"
                cfg.remote_dir="self:/fresh"
                assert await upload() and not original.exists()
                assert (source.parent/"fresh"/original.name).read_bytes()==b"original"
                # Ambient options must not bypass the no-overwrite guarantee.
                os.environ["RCLONE_NO_CHECK_DEST"]="true"
                original.write_bytes(b"unrelated")
                for dest,target in ((str(remote),remote),("backup:",remote),("self:/existing",existing.parent)):
                    cfg.remote_dir=dest
                    occupied=target/original.name
                    occupied.write_bytes(b"occupied!")
                    assert not await upload(),dest
                    assert occupied.read_bytes()==b"occupied!" and original.read_bytes()==b"unrelated"
                cfg.before_upload_file_zip=True
                original=source/"doc.zip"
                original.write_bytes(b"local zip")
                for dest in ("aliaslocal:","self:/downloads"):
                    cfg.remote_dir=dest
                    assert not await upload() and original.read_bytes()==b"local zip"
                del os.environ["RCLONE_NO_CHECK_DEST"]
                # listremotes can still say drive while actual access is SFTP.
                cfg.before_upload_file_zip=False
                config.write_text("[self]\\ntype = drive\\n")
                os.environ.update(RCLONE_CONFIG_SELF_TYPE="sftp",RCLONE_CONFIG_SELF_HOST="127.0.0.1",
                    RCLONE_CONFIG_SELF_PORT="23804",RCLONE_CONFIG_SELF_USER="test",
                    RCLONE_CONFIG_SELF_PASS=encoded.strip())
                assert subprocess.check_output(["rclone","cat","self:/downloads/doc.zip"])==b"local zip"
                assert not await upload() and original.read_bytes()==b"local zip"
            finally:
                server.terminate()
asyncio.run(smoke())
"""


def docker(*args, expected=0, timeout=240):
    env = os.environ.copy()
    for name in ("TMD_WEB_PORT", "TMD_WEB_INTERNAL_PORT", "COMPOSE_PROJECT_NAME"):
        env.pop(name, None)
    p = subprocess.run(
        ["docker", *args],
        text=True,
        capture_output=True,
        timeout=timeout,
        cwd=ROOT,
        env=env,
    )
    if p.returncode != expected:
        # This process runs only offline diagnostic commands on test volumes.
        raise RuntimeError(
            f"Docker {args[0]} exited {p.returncode}, expected {expected}. "
            f"{p.stdout[-900:]} {p.stderr[-900:]}"
        )
    return p.stdout.strip()


def verify_layout(model, root, *, quick=False, media=False):
    """Keep builds, data and the implicit Compose project rooted above docker/."""
    if model["name"] != root.name or list(model["services"]) != [
        "telegram_media_downloader"
    ]:
        raise RuntimeError("Expected one isolated service")
    service = model["services"]["telegram_media_downloader"]
    if Path(service["build"]["context"]).resolve() != root.resolve():
        raise RuntimeError("Compose build context moved away from the project root")
    folders = ["log", "temp"]
    folders.extend(["settings"] if quick else ["config.yaml", "data.yaml"])
    volumes = {"state": "/state", "keys": "/keys", "sessions": "/app/sessions"}
    if media:
        volumes["media"] = "/app/downloads"
    else:
        folders.append("downloads")
    expected = {f"/app/{p}": ("bind", (root / p).resolve()) for p in folders}
    expected.update({target: ("volume", name) for name, target in volumes.items()})
    mounts = {
        v["target"]: (
            v["type"],
            Path(v["source"]).resolve() if v["type"] == "bind" else v["source"],
        )
        for v in service["volumes"]
    }
    if (
        mounts != expected
        or set(model["volumes"]) != set(volumes)
        or any(
            v.get("external") or v["name"] != f"{root.name}_{name}"
            for name, v in model["volumes"].items()
        )
    ):
        raise RuntimeError("Unexpected Compose mounts or named volumes")
    return service


def verify_bridge(model, root, port, *, quick=False, media=False):
    service = verify_layout(model, root, quick=quick, media=media)
    (mapping,) = service["ports"]
    if (
        service.get("network_mode")
        or mapping.get("host_ip") != "127.0.0.1"
        or int(mapping["published"]) != port
        or mapping["target"] != 5000
        or mapping["protocol"] != "tcp"
        or service["environment"].get("TMD_WEB_PUBLISHED_PORT") != str(port)
        or service["environment"].get("TMD_WEB_INTERNAL_PORT") != "5000"
    ):
        raise RuntimeError("Unsafe bridge publishing or mounts")


def bridge_check(image, platform, *, quick=False):
    """Exercise the actual Docker port mapping without Telegram credentials."""
    with tempfile.TemporaryDirectory(prefix="tmd-bridge-") as tmp:
        root = Path(tmp)
        name = "docker/quick.yaml" if quick else "docker-compose.yaml"
        base = root / name
        base.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / name, base)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if quick:
            (root / "settings").mkdir()
        else:
            secret = secrets.token_hex(24)
            (root / "config.yaml").write_text(
                f'chat: []\nenable_web: true\nweb_login_secret: "{secret}"\n',
                encoding="utf8",
            )
            shutil.copyfile(ROOT / "examples/data.example.yaml", root / "data.yaml")
        for directory in ("downloads", "log", "temp"):
            (root / directory).mkdir()
        env = root / ".env"
        env.write_text(f"TMD_WEB_PORT={port}\n", encoding="ascii")
        override = root / "local.json"
        override.write_text(
            json.dumps(
                {
                    "services": {
                        "telegram_media_downloader": {
                            "image": image,
                            "platform": platform,
                            "pull_policy": "never",
                        }
                    }
                }
            ),
            encoding="utf8",
        )
        cmd = [
            "compose",
            "--project-directory",
            tmp,
            "--env-file",
            str(env),
            "-f",
            str(base),
            "-f",
            str(override),
        ]
        model = json.loads(docker(*cmd, "config", "--format", "json"))
        verify_bridge(model, root, port, quick=quick)
        try:
            docker(*cmd, "up", "-d", "--no-build", "--pull", "never")
            browser = Browser(port)
            browser.wait()
            if quick:
                secret = docker(
                    *cmd,
                    "exec",
                    "-T",
                    "telegram_media_downloader",
                    "python",
                    "-c",
                    "from pathlib import Path; from module.config_yaml import config_yaml; "
                    "print(config_yaml().load(Path('/app/settings/config.yaml').read_text())['web_login_secret'])",
                )
                logs = docker(*cmd, "logs", "--no-color")
                if (
                    len(secret) != 8
                    or secret in logs
                    or browser.origin not in logs
                    or "web_login_secret" not in logs
                    or not (root / "settings/data.yaml").is_file()
                ):
                    raise RuntimeError(
                        "Fresh Docker setup or password redaction failed"
                    )
            if b"/assets/app.js" not in browser.call("/"):
                raise RuntimeError("Web UI unavailable through the bridge")
            browser.call("/api/state", expected=401)
            browser.call("/api/session")
            origin = browser.origin
            browser.origin = "http://127.0.0.1:5000"
            browser.call("/api/unlock", {"password": secret}, expected=403)
            browser.origin = origin
            browser.call("/api/unlock", {"password": secret})
            browser.wait(phase="setup")
            print(
                platform,
                f"local bridge {port}:5000, origin and Web unlock passed",
                flush=True,
            )
        finally:
            docker(*cmd, "down", "--volumes", "--timeout", "5")


def compose_check(image, platform):
    # Never read real configuration or interpolate a developer's .env here.
    service = "telegram_media_downloader"
    with tempfile.TemporaryDirectory(prefix="tmd-compose-") as tmp:
        root = Path(tmp)
        base = root / "docker-compose.yaml"
        env = root / "empty.env"
        env.touch()
        shutil.copyfile(ROOT / "docker-compose.yaml", base)
        for name in ("config", "data"):
            shutil.copyfile(
                ROOT / "examples" / (name + ".example.yaml"), root / (name + ".yaml")
            )
        # The starter template intentionally has no subscriptions.
        cfg = root / "config.yaml"
        cfg.write_text(
            cfg.read_text("utf8").replace("chat: []", "chat: [{chat_id: -1001234567}]"),
            "utf8",
        )
        for name in ("downloads", "log", "temp"):
            (root / name).mkdir()
        # The container runs with umask 077. Own both bind-mounted output
        # directories on the host so a non-root runner can remove them.
        # The separate volume test still exercises creation from scratch.
        probe = root / "downloads" / "tmd-runtime-check"
        probe.mkdir(mode=0o700)
        (probe / "Unicode 测试").mkdir(mode=0o700)
        override = root / "isolated.json"
        override.write_text(
            json.dumps(
                {
                    "services": {
                        service: {
                            "image": image,
                            "platform": platform,
                            "network_mode": "none",
                            "pull_policy": "never",
                        }
                    }
                }
            ),
            encoding="utf8",
        )
        base_cmd = [
            "compose",
            "--project-directory",
            tmp,
            "--env-file",
            str(env),
            "-f",
            str(base),
        ]
        model = json.loads(docker(*base_cmd, "config", "--format", "json"))
        verify_bridge(model, root, 5000)
        (root / "docker").mkdir()
        for variant in ("host", "media"):
            name = f"docker/{variant}.yaml"
            shutil.copyfile(ROOT / name, root / name)
        host = json.loads(
            docker(
                *base_cmd[:-1],
                str(root / "docker/host.yaml"),
                "config",
                "--format",
                "json",
            )
        )
        legacy = verify_layout(host, root)
        if (
            legacy.get("network_mode") != "host"
            or legacy.get("ports")
            or "TMD_WEB_PUBLISHED_PORT" in legacy.get("environment", {})
            or sorted(legacy["volumes"], key=lambda v: v["target"])
            != sorted(model["services"][service]["volumes"], key=lambda v: v["target"])
        ):
            raise RuntimeError("Standalone host networking or mounts have changed")
        media = json.loads(
            docker(
                *base_cmd,
                "-f",
                str(root / "docker/media.yaml"),
                "config",
                "--format",
                "json",
            )
        )
        verify_bridge(media, root, 5000, media=True)
        cmd = base_cmd + ["-f", str(override)]
        isolated = json.loads(docker(*cmd, "config", "--format", "json"))
        test = verify_layout(isolated, root)
        if test["network_mode"] != "none" or test["image"] != image:
            raise RuntimeError("Unsafe compose test definition")
        try:
            run = [
                *cmd,
                "run",
                "--rm",
                "--no-deps",
                "-T",
                service,
                "python",
            ]
            for expected in ("created", "reused"):
                result = json.loads(
                    docker(*run, "media_downloader.py", "--check-runtime", "--volumes")
                )
                if (
                    not result["ok"]
                    or result["ipc"] != 2
                    or result["network"] is not False
                    or not result["reopen"]
                    or result["storage"] != expected
                ):
                    raise RuntimeError("Compose round trip failed")
            docker(
                *run,
                "-c",
                CHECK
                + """
from tmd_grammers import Journal
from module.app import Application
from module.language import Language
from module.progress import Pending, Progress
from module.web_tasks import TaskRegistry
app = Application("config.yaml","data.yaml","compose-test")
app.load_config()
assert not app.bot_token and not app.enable_web
assert app.web_host == "0.0.0.0" and app.web_port == 5000
assert app.telegram_backend == "rust_ipc"
app.set_language(Language.ZH)
app.update_config()
journal = Journal(Path(app.session_file_path) / "user-v2.db")
Progress(journal.db, "compose-test", 8).add([Pending(9)], 18)
journal.close()
""",
            )
            # Exit during the real EBUSY fallback. A fresh --rm container must
            # recover from the state volume, not from its predecessor's /app.
            before = cfg.read_bytes()
            if before.startswith(b"web_port:"):
                raise RuntimeError("The crash probe must change the first nine bytes")
            docker(
                *run,
                "-c",
                """
import os
from module import state_files
from module.config_yaml import config_yaml
from module.mounted_yaml import _marker
from pathlib import Path
def crash(src, dst):
    marker = _marker(Path("config.yaml").resolve())
    assert marker.is_file() and marker.stat().st_mode & 0o077 == 0
    dst.write(src.read(9))
    dst.flush()
    os.fsync(dst.fileno())
    os._exit(47)
state_files.shutil.copyfileobj = crash
state_files.atomic_yaml(config_yaml(), {"web_port": 6000, "chat": []}, "config.yaml")
""",
                expected=47,
            )
            if cfg.read_bytes() != b"web_port:" + before[9:]:
                raise RuntimeError("Did not reach the interrupted bind write")
            docker(
                *run,
                "-c",
                """
from pathlib import Path
from tmd_grammers import Journal
from module.app import Application
from module.language import Language
from module.progress import Progress
app = Application("config.yaml","data.yaml","compose-recovered")
app.load_config()
assert app.language is Language.ZH and list(app.chat_download_config) == [-1001234567]
progress = Progress(Journal(Path(app.session_file_path) / "user-v2.db").db, "compose-test", 8)
assert progress.next == 18 and [row.mid for row in progress.pending()] == [9]
assert not list(Path("/state").glob(".yaml-*.pending"))
""",
            )
            if before != cfg.read_bytes():
                raise RuntimeError("Interrupted Compose write was not restored exactly")
            print(
                platform,
                "isolated Compose configuration, storage, restart and bind recovery passed",
                flush=True,
            )
        finally:
            docker(*cmd, "down", "--volumes", "--timeout", "5")


def check_candidate(wheels, arch, actual):
    cpu = {"amd64": "x86_64", "arm64": "aarch64"}[arch]
    (wheel,) = wheels.glob(f"tmd_grammers-*-py3-none-manylinux_2_28_{cpu}.whl")
    with zipfile.ZipFile(wheel) as archive:
        expected = hashlib.sha256(
            archive.read("tmd_grammers/_bin/tdl-rust")
        ).hexdigest()
    if actual != expected:
        raise RuntimeError("Docker worker differs from the candidate wheel")


def check(image, arch, wheels=None):
    platform = f"linux/{arch}"
    actual = docker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image)
    if actual != platform:
        raise RuntimeError("Wrong image platform " + actual)
    prefix = "tmd-smoke-" + secrets.token_hex(10)
    label = "tmd.check=" + prefix
    mounts = []
    owned = []

    def launch(*args, timeout=240):
        return docker(
            "run",
            "--rm",
            "--pull",
            "never",
            "--network",
            "none",
            "--platform",
            platform,
            *mounts,
            image,
            *args,
            timeout=timeout,
        )

    def probe(expect):
        result = json.loads(
            launch("python", "media_downloader.py", "--check-runtime", "--volumes")
        )
        if (
            result.get("ipc") != 2
            or result.get("storage") != expect
            or not result.get("ok")
            or not result.get("reopen")
            or result.get("network") is not False
        ):
            raise RuntimeError("Invalid volume persistence or worker reply")
        print(platform, result, flush=True)

    digest = launch("python", "-c", INSPECT)
    if wheels is not None:
        check_candidate(wheels, arch, digest)
    print(platform, "worker SHA-256", digest, flush=True)
    print(
        launch(
            "python",
            "-c",
            (ROOT / "ci/web_smoke.py").read_text(encoding="utf-8"),
            "--script",
            "/app/media_downloader.py",
            timeout=420,
        ),
        flush=True,
    )
    launch("python", "-c", RCLONE)
    print(
        platform,
        "offline rclone copy, ZIP, retry, collision and deletion policy passed",
        flush=True,
    )
    print(launch("rclone", "version").splitlines()[0], flush=True)
    rules = (ROOT / ".dockerignore").read_text("utf-8").splitlines()
    allowed = {rule[1:] for rule in rules if rule.startswith("!")}
    if "**" not in rules or any(
        rule.endswith("/") or any(x in rule for x in ("?", "*", "[", ".."))
        for rule in allowed
    ):
        raise RuntimeError("Docker build requires an explicit file allowlist")
    expected = {p for p in allowed if not p.startswith("wheelhouse/")} - {
        "Dockerfile",
        "docker/entrypoint.sh",
    }
    inventory = launch(
        "python",
        "-c",
        """
import json
from pathlib import Path
print(json.dumps(sorted(str(p) for p in Path(".").rglob("*") if p.is_file() and str(p)!="rclone/rclone")))
""",
    )
    if set(json.loads(inventory)) != expected:
        raise RuntimeError("Image contents differ from the Docker allowlist")
    compose_check(image, platform)
    bridge_check(image, platform)
    bridge_check(image, platform, quick=True)
    try:
        for i, path in enumerate(
            ("/state", "/keys", "/app/sessions", "/app/downloads")
        ):
            name = f"{prefix}-{i}"
            docker("volume", "create", "--label", label, name)
            value = docker(
                "volume", "inspect", "--format", '{{index .Labels "tmd.check"}}', name
            )
            if value != prefix:
                raise RuntimeError("Unexpected test volume")
            owned.append(name)
            mounts.extend(["--mount", "type=volume,src=" + name + ",dst=" + path])
        probe("created")
        probe("reused")
        launch("python", "-c", CHECK)
        path = "/keys/tmd-runtime-check/probe.key"
        for operation, reason in (
            ("key.chmod(0o644)", "invalid_key_file"),
            ("key.chmod(0o600); key.write_bytes(os.urandom(32))", "invalid_vault"),
            ("key.unlink()", "invalid_key_file"),
        ):
            launch(
                "python",
                "-c",
                f"import os; from pathlib import Path; key=Path({path!r}); {operation}",
            )
            hello = json.dumps(
                dict(
                    v=2,
                    epoch="a" * 32,
                    root="/app/downloads/tmd-runtime-check",
                    max_bytes=1 << 20,
                    require=["status"],
                )
            )
            code = f"""
import os,json,subprocess
from tmd_grammers.client import _EXECUTABLE
env=dict(os.environ, TMD_PROFILE_DIR="/state/tmd-runtime-check", TMD_KEY_FILE={path!r})
p=subprocess.run([_EXECUTABLE,"--check-runtime"],env=env,input={hello!r}+"\\n",text=True,capture_output=True,timeout=60)
assert p.returncode and json.loads(p.stdout)["error"] == {reason!r}, p.stdout
"""
            launch("python", "-c", code)
        launch(
            "python",
            "-c",
            f"from pathlib import Path; assert not Path({path!r}).exists()",
        )
        print(
            platform,
            "private mode, wrong-key and missing-key checks passed",
            flush=True,
        )
    finally:
        for name in owned:
            docker("volume", "rm", name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--arch", required=True, choices=("amd64", "arm64"))
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    check(args.image, args.arch, args.wheelhouse)
