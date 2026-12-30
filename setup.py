"""Build a source installation with the same runtime dependencies as Docker."""

from pathlib import Path
import runpy

from setuptools import setup
from setuptools.command.build_py import build_py

ROOT = Path(__file__).resolve().parent


def requirements(path):
    return [
        line.strip()
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


class SourceModules(build_py):
    def find_package_modules(self, package, package_dir):
        # PLY created this untracked file in older checkouts.
        return [
            item
            for item in super().find_package_modules(package, package_dir)
            if item[1] != "parsetab"
        ]


setup(
    name="telegram-media-downloader",
    version=runpy.run_path(str(ROOT / "utils/__init__.py"))["__version__"],
    author="tangyoha",
    author_email="tangyoha@gmail.com",
    description="Download Telegram media with a Rust user session and optional Python Bot",
    url="https://github.com/tangyoha/telegram_media_downloader",
    license="MIT",
    python_requires=">=3.11",
    install_requires=requirements("requirements/runtime.txt")
    + requirements("requirements/engine.txt"),
    py_modules=["media_downloader"],
    packages=["module", "utils", "module.examples"],
    package_dir={"module.examples": "examples"},
    include_package_data=False,
    package_data={
        "module": [
            "static/app/*.html",
            "static/app/*.css",
            "static/app/*.js",
            "static/app/notices.txt",
            "static/app/art/*.svg",
            "static/app/art/LICENSE",
        ],
        "module.examples": [
            "config.example.yaml",
            "config.full.example.yaml",
            "data.example.yaml",
        ],
    },
    cmdclass={"build_py": SourceModules},
    entry_points={
        "console_scripts": ["telegram-media-downloader=media_downloader:cli"]
    },
)
