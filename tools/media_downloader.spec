# Build on Windows x64 after installing the matching tmd-grammers wheel.
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata, get_package_paths

root = Path(SPECPATH).parent
worker = Path(get_package_paths("tmd_grammers")[1]) / "_bin" / "tdl-rust.exe"
resources = [
    (str(root / "module/static/app"), "module/static/app"),
    (str(root / "examples/config.example.yaml"), "examples"),
    (str(root / "examples/config.full.example.yaml"), "examples"),
    (str(root / "examples/data.example.yaml"), "examples"),
    (str(root / "LICENSE"), "."),
]
a = Analysis(
    [str(root / "tools/windows_entry.py")],
    pathex=[str(root)],
    binaries=[(str(worker), "tmd_grammers/_bin")],
    datas=resources + copy_metadata("tmd-grammers"),
    hiddenimports=["tmd_grammers.login", "tmd_grammers.reconcile", "tgcrypto"],
    module_collection_mode={"module.filter": "py"},
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="tdl",
    debug=False, strip=False, upx=False, console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="tdl")
