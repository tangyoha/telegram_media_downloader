# Contributing to Telegram Media Downloader

Use [Issues](https://github.com/tangyoha/telegram_media_downloader/issues) for bug reports and feature requests. For questions and early ideas, start a [Discussion](https://github.com/tangyoha/telegram_media_downloader/discussions). Please read our [Code of Conduct](./CODE_OF_CONDUCT.md).

## Set up a development checkout

Fork the repository, clone your fork, and run these commands from its root. Choose a descriptive branch name for your change.

```sh
git remote add upstream https://github.com/tangyoha/telegram_media_downloader.git
git fetch upstream
git switch -c 52-fix-expired-file-reference upstream/master
python -m venv .venv
```

Use CPython 3.11–3.15. Activate the environment with `. .venv/bin/activate` on Linux or macOS, or `.\.venv\Scripts\Activate.ps1` in PowerShell.

Check [the engine version pin](../requirements/engine.txt) on your branch. If the version is still a candidate, follow [Engine wheels](https://github.com/tangyoha/telegram_media_downloader/wiki/Source-EN) to verify the matching wheel and put it in `wheelhouse/`. Install it separately so pip can still fetch the other dependencies from the public index.

```sh
python -m pip install -r requirements/runtime.txt -r requirements/dev.txt
python -m pip install --only-binary=:all: --no-index --find-links=wheelhouse -r requirements/engine.txt
```

When switching between candidates with the same version, keep only the verified wheel for your platform in `wheelhouse/` and add `--no-cache-dir --force-reinstall` to the second command.

Once the pinned engine is available on PyPI for your platform, you can use `python -m pip install -r requirements.txt -r requirements/dev.txt` or `make dev_install` instead.

## Check a change

From the project root, run the following checks in the activated environment. These tests use fixtures. You do not need a Telegram account, a Bot token or your personal configuration.

```sh
python -m ruff check module utils tests tools ci media_downloader.py setup.py
python -m pytest -q tests
python -m unittest discover -s ci -v
```

`make check` runs the same Ruff command. The optional [pre-commit hook](../.pre-commit-config.yaml) runs the local Ruff installation on staged Python files. Follow [PEP 8](https://peps.python.org/pep-0008/), use type hints for new code, and document behavior that callers need to know.

### React changes

Follow the [web UI design guide](../frontend/DESIGN.md) for layout, controls and reference images. Run `npm run test:visual` from `frontend/` after rebuilding to compare screenshots in the pinned Linux amd64 Docker container.

Use Node.js and npm. Set `Q_BROWSER` to the path of an installed Chrome or Chromium executable. The browser test starts a temporary local server using the active Python environment. If needed, set `PYTHON` to that environment's Python executable.

```sh
cd frontend
npm ci --ignore-scripts --no-audit --no-fund
npm run build
npm test
cd ..
git diff -- module/static/app
```

Review the generated changes and include the rebuilt files with the source. CI rebuilds the bundle and checks that the committed output matches.

### Installation and packaging checks

Install `uv` on your PATH. CI uses `uv==0.13.17`. To test the candidate on one interpreter, use the same wheel directory as above.

```sh
python ci/verify.py test --versions 3.12 --wheelhouse wheelhouse
```

Omit `--versions 3.12` to cover all five Python versions locally, or run `make test WHEELHOUSE=wheelhouse`. For a published engine, omit `--wheelhouse wheelhouse` or run `make test`. These checks create disposable environments. The 3.12 pass also verifies the installed application, Web startup and Rust worker.

[Application CI](./workflows/ci.yml) selects the engine source once for the entire run. Only a pull request with an unpublished engine can build the pinned candidate. If a release is partially available, CI waits for all five wheels. Public builds require matching SHA-256 digests from the release API and the installer index.

CI builds a native ZIP for Windows x64 and separate tarballs for Linux x64, Linux ARM64, macOS Intel and macOS Apple Silicon. Each runner unpacks its archive, checks the executable headers, worker digest and web assets, then checks the runtime, Web access, first launch and restart from a path containing spaces and non-ASCII characters. Linux builds run inside pinned manylinux_2_28 images and the resulting archives run again on Ubuntu. CI also tests desktop and mobile web flows on Linux AMD64 and builds both native Docker images.

With Python 3.12 and uv on your PATH, run `python ci/verify.py bundle` on the target host. To reproduce the Linux baseline, run `bash ci/linux_bundle.sh linux-x64` or `bash ci/linux_bundle.sh linux-arm64` with Docker on the matching native machine. For a candidate engine append `--wheelhouse wheelhouse` to the command. Use a clean checkout. The archives and checksum file go to `dist/`.

The `packages` job verifies all five artifacts and assembles `release-files`. A normal pull request exercises this step without publishing anything. The [tag workflow](./workflows/publish.yml) verifies the manifest digest from that run and uploads the five tested archives and `SHA256SUMS`.

## Open a pull request

Add a regression test for a bug or cover the new feature. Update the user documentation if behavior changes. Keep private configuration, login data, wheels and downloaded files out of Git. Push your branch and [open a pull request](https://github.com/tangyoha/telegram_media_downloader/compare) with the problem, the change and the checks you ran.

### Commit Message

telegram-media-downloader uses a convention for commit message prefixes and layout. Here are some common prefixes along with general guidelines for when to use them:
```
<prefix>: <subject>
<-- OPTIONAL -->
<BLANK LINE>
<body>
```

#### Prefix

Must be one of the following:
-  **add**: Adding a new file
-  **ci**: Changes to CI configuration files and scripts (example: files inside `.github` folder)
-  **clean**: Code cleanup
-  **docs**: Additions/updates to documentation
-  **enh**: Enhancement, new functionality
-  **fix**: Bug fix
-  **perf**: A code change that improves performance
-  **refactor**: A code change that neither fixes a bug nor adds a feature
-  **style**: Changes that do not affect the meaning of the code (white-space, formatting, etc)
-  **test**: Additions/updates to tests
-  **type**: Type annotations

#### Subject

Please reference the relevant GitHub issues in your commit message using  #1234.
-  a subject line with  `<  80`  chars.
-  summary in present tense.
-  not capitalized.
-  no period at the end.

#### Commit Message Body

Just as in the summary, use the imperative, present tense.

Explain the motivation for the change in the commit message body. This commit message should explain  _why_  you are making the change. You can include a comparison of the previous behavior with the new behavior in order to illustrate the impact of the change.
