# Build on the target system with the matching tmd-grammers wheel.
import os
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata, get_package_paths

root = Path(SPECPATH).parent
worker = Path(get_package_paths("tmd_grammers")[1]) / "_bin" / (
    "tdl-rust.exe" if os.name == "nt" else "tdl-rust"
)
resources = [
    (str(root / "module/static/app"), "module/static/app"),
    (str(root / "examples/config.example.yaml"), "examples"),
    (str(root / "examples/config.full.example.yaml"), "examples"),
    (str(root / "examples/data.example.yaml"), "examples"),
    (str(root / "LICENSE"), "."),
]
# All standalone builds share the first-run path handling from the Windows launcher.
a = Analysis(
    [str(root / "tools/windows_entry.py")],
    pathex=[str(root)],
    datas=resources + copy_metadata("tmd-grammers"),
    hiddenimports=["tmd_grammers.login", "tmd_grammers.reconcile", "tgcrypto"],
    module_collection_mode={"module.filter": "py"},
    noarchive=False,
    optimize=0,
)
# The worker is a separate program. Add it after Analysis so PyInstaller
# copies its original bytes and mode without rewriting or re-signing Mach-O.
a.datas.append((f"tmd_grammers/_bin/{worker.name}", str(worker), "DATA"))
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="tdl",
    debug=False, strip=False, upx=False, console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="tdl")
