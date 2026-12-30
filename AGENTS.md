# Working on Telegram Media Downloader

| Task | Read first |
| --- | --- |
| Set up, test or package the app | [Contributing guide](.github/CONTRIBUTING.md) |
| Change the web app | [Frontend instructions](frontend/AGENTS.md) and [UI skill](.agents/skills/tmd-ui/SKILL.md) |
| Change the download engine | [tmd-grammers](https://github.com/tangyoha/tmd-grammers), pinned in `requirements/engine.txt`, `module/engine_contract.py` and `.dockerignore` |

## Release a version

Tag only when the maintainer asks for it. Pushing a `v*` tag publishes the GitHub release and the Docker images, and the tag cannot be moved or deleted.

1. **Prepare one pull request to `master`.** Set the version in `utils/__init__.py`. Update it in both READMEs, `docker-compose.yaml`, `docker/` and `docs/wiki/`.
2. **Write `docs/releases/vX.Y.Z.md` in the same pull request**, starting from the previous file. Keep the shared introduction and downloads on top, then all of the Chinese notes, then all of the English notes. Do not alternate languages. Give both parts the same items and issue links. CI fails without this file.
3. **Merge with a merge commit**, wait for CI on `master`, then tag that commit. The workflow uses the file as the release text and `vX.Y.Z, YYYY-MM-DD` as the title.
4. **Check the result.** Look for five archives, `SHA256SUMS` and both Docker platforms. For a stable version, `latest` must point to the same image and the release must be marked as latest.
5. **Sync the documentation.** Copy `docs/wiki/` to the GitHub wiki after checking that nobody edited those pages there. Other guides, such as Upgrade, Recovery and Windows, exist only on the wiki, so update them too. Then fast-forward `dev` to `master`.
