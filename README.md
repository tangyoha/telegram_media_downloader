<h1 align="center">Telegram Media Downloader</h1>

<p align="center">
<a href="https://deepwiki.com/tangyoha/telegram_media_downloader"><img alt="DeepWiki" src="https://img.shields.io/badge/DeepWiki-Documentation-blue"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/actions"><img alt="Application CI" src="https://github.com/tangyoha/telegram_media_downloader/actions/workflows/ci.yml/badge.svg"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/blob/master/LICENSE"><img alt="License: MIT" src="https://black.readthedocs.io/en/stable/_static/license.svg"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/releases">
<img alt="Release" src="https://img.shields.io/github/v/release/tangyoha/telegram_media_downloader?display_name=tag"></a>
</p>

<h3 align="center">
  <a href="./README_CN.md">中文</a><span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/discussions/categories/ideas">Feature request</a>
  <span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/issues">Report a bug</a>
  <span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/discussions">Discussions</a>
  <span> & </span>
  <a href="https://t.me/TeegramMediaDownload">Telegram Community</a>
</h3>

> **Topic-folder fork.** Add one forum group task and save filtered messages in separate topic folders. See the branch summary below, the [English project guide](./README_TOPIC_EN.md) or [中文项目说明](./README_TOPIC.md).

## Topic-folder changes in this branch

This fork is based on upstream master at commit [761c8b8](https://github.com/tangyoha/telegram_media_downloader/commit/761c8b807a7192376633956288f63db4ec13b5cb). Upstream keeps its existing folder rules. This branch adds optional per-topic routing for messages from a Telegram forum group.

| Area | Upstream master | Topic-folder branch |
| --- | --- | --- |
| Folder routing | Uses the configured source, date and media-type layers | Adds a topic folder based on each source message's Telegram topic ID |
| Filtering | Applies the existing download filters | Preserves the filters and only routes messages accepted for download |
| Web settings | Has no topic-folder selector | Adds name_ID, ID-only and name-only modes with previews in four languages |
| Topic title lookup | The original engine does not provide the needed title query | Adds a matching engine patch and keeps a numbered folder-name fallback |

The main changes are in the downloader and folder persistence code, the Settings page and four locale files, the generated Web bundle, the paired Telegram engine patch, the Windows x64 build script and regression tests. Key files are media_downloader.py, module/topic_folders.py, module/user_client.py, frontend/src/Settings.jsx, frontend/src/settingsModel.js, frontend/src/locales/, module/static/app/app.js, tools/topic-engine.patch, tools/build_topic_windows.py and tests/test_topic_folders.py.

**Verification** includes 325 Python tests passed, 1 platform-specific test skipped and 212 passing subtests. Topic-path previews passed for all three naming modes and four interface languages. A limited Windows forum-group trial observed downloaded output in seven topic folders.

**Build scope** is Windows x64. The branch contains the source and build script. It does not include a portable ZIP or EXE. The local label 3.0.2-topic.3 is not an upstream release.

Read the [English implementation guide](./README_TOPIC_EN.md) or [中文改版说明](./README_TOPIC.md) for setup, changed files, compatibility requirements and test details.

Paste a Telegram message link into the web app to save photos, videos and files. You can also download channel history, send tasks to your own bot or upload files to cloud storage.

**[Windows](#windows) · [Docker](#docker) · [Linux and macOS](#linux-and-macos) · [Source](#from-source) · [First download](#first-download) · [Upgrade to 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) · [Guides](https://github.com/tangyoha/telegram_media_downloader/wiki/Home)**

> [Download 3.0.2](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.2) for Windows, Linux and macOS or [install with Docker](#docker). New installations create their own configuration on first launch.

<table>
  <tr>
    <td align="center" valign="middle" width="220">
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank">
        <img src="./screenshot/swiftproxy_logo.png" alt="Swiftproxy" width="185" />
      </a>
    </td>
    <td valign="middle">
      <sub>Sponsored by</sub><br />
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank"><strong>Swiftproxy</strong></a> offers 90M+ clean residential IPs across 220+ locations, with rotating and static proxies for cross-region Telegram access and media downloads. Non-expiring residential proxy traffic. Free testing available, with 10% off using code <code>PROXY90</code>.
    </td>
  </tr>
</table>

![Task queue and download details in English](./screenshot/task-queue-en.png)

Track progress, pause or resume a download. On desktop, the queue and details scroll independently while the toolbar stays visible. The app follows your browser language. Use the menu at the top right to switch between English, Simplified Chinese, Russian and Ukrainian.

## Quick start

Pick one option for a fresh install. The app creates your configuration and an **8-character random password** for local access. If you have an existing setup, [follow the upgrade guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) to keep your settings, progress and sessions.

### Windows

Download the [Windows x64 ZIP](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-windows-x64.zip), verify it and extract the entire archive to a writable folder. Double-click **`tdl.exe`** and keep its console open. Your browser opens automatically. Find `web_login_secret` in `config.yaml` beside the executable.

[Download and verify the Windows bundle](https://github.com/tangyoha/telegram_media_downloader/wiki/Windows-EN) · [Sign in and download](#first-download)

<details>
<summary>Verify the ZIP with SHA256SUMS in PowerShell</summary>

Save [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/SHA256SUMS) beside the ZIP and run this before extracting.

```powershell
$zip = 'telegram-media-downloader-3.0.2-windows-x64.zip'
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$entry = @(Get-Content -LiteralPath .\SHA256SUMS | Where-Object { $_.EndsWith("  $zip") })
if ($entry.Count -eq 1 -and $entry[0] -eq "$hash  $zip") { 'SHA-256 OK' } else { throw 'SHA-256 mismatch' }
```

</details>

### Linux and macOS

The archives include Python and the Rust worker. Choose your package below and download [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/SHA256SUMS). [Check your architecture and installation steps](https://github.com/tangyoha/telegram_media_downloader/wiki/Native-Packages-EN)

| System | x64 (Intel or AMD) | ARM64 |
| --- | --- | --- |
| Linux, glibc 2.28+ | [linux-x64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-linux-x64.tar.gz) | [linux-arm64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-linux-arm64.tar.gz) |
| macOS | [macos-x64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-macos-x64.tar.gz) | [macos-arm64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-macos-arm64.tar.gz) (Apple Silicon) |

macOS archives have no Apple Developer ID signature or notarization. In a new writable directory, set `archive` to the actual filename.

```sh
archive='telegram-media-downloader-3.0.2-linux-x64.tar.gz'
if command -v sha256sum >/dev/null; then
  sha256sum "$archive"
else
  shasum -a 256 "$archive"
fi
```

Compare the hash with the matching filename in `SHA256SUMS`. Only continue if it matches. Keep the whole `tdl` directory together, including symbolic links.

```sh
tar -xzf "$archive" && cd tdl && ./tdl --check-runtime && ./tdl
```

Open the URL printed in the terminal. Find `web_login_secret` in `tdl/config.yaml`. [Sign in and download](#first-download)

### Docker

For a new installation, save the [quick setup file](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.2/docker/quick.yaml) as `docker-compose.yaml` in an **empty directory**. Use Docker Compose v2 to pull the 3.0.2 image. For an existing deployment, [follow the upgrade guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN#docker).

```sh
docker compose pull
docker compose up -d --no-build
docker compose logs -f
```

Open the address printed in the logs. Find `web_login_secret` in `settings/config.yaml`. Press Ctrl+C to stop following the logs and leave the service running. [Docker guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English) · [Synology NAS in Chinese](https://github.com/tangyoha/telegram_media_downloader/wiki/使用群晖的docker安装-telegram_media_downloader)

### From source

On macOS or Linux, use Python 3.11–3.15. Run these commands from the source directory. The first two are only needed once.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python media_downloader.py
```

The terminal shows the URL and where to find your password. Setup tries `http://127.0.0.1:5000/` first. If that port was busy, use the address printed at startup. [Source setup and dependencies](https://github.com/tangyoha/telegram_media_downloader/wiki/Source-EN)

<details>
<summary>Install with an AI assistant</summary>

```text
Install https://github.com/tangyoha/telegram_media_downloader using the README for this version.
Detect my OS and keep existing settings, sessions and download progress. Keep web access local.
Tell me the URL and how to find my password locally. I'll sign in to Telegram myself.
```

</details>

## First download

1. **Unlock the web app.** Open the address shown at startup. Use the value of `web_login_secret`. Keep it separate from your Telegram two-step verification password.
2. **Sign in to Telegram.** Enter your own [API ID and API Hash](https://my.telegram.org/apps) in Settings. On your phone, open Telegram → Settings → Devices → Link Desktop Device and scan the QR code, or sign in with your phone number.
3. **Paste a link.** Create a download task. Try this [public document](https://t.me/minios_news/354). Look in `downloads/` when the task completes.

Leave `chat: []` for individual links. The app saves your Telegram authorization. Usually you only need to unlock the web app after a restart. [Step-by-step guide](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download-EN)

## Guides

| What do you want to do? | Start here |
| --- | --- |
| Download a range of messages or filter by file type | [Batch downloads and filters](https://github.com/tangyoha/telegram_media_downloader/wiki/Download-Guide-EN) |
| Send tasks from a phone, forward or watch messages | [Bot setup and commands](https://github.com/tangyoha/telegram_media_downloader/wiki/Bot-Guide-EN) |
| Change folders, file names, queue settings or cloud uploads | [Configuration](https://github.com/tangyoha/telegram_media_downloader/wiki/Configuration-EN) · [rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) |
| Configure a proxy, enable remote access or troubleshoot HTTP 403 | [Networking](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN) |
| Migrate or resume interrupted tasks | [Upgrade to 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) · [Recovery](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery-EN) |

## FAQ

**How do I limit Bot downloads to 100 MB?** Set `bot_download_filter: "file_size <= 100MB"` at the top level of `config.yaml` and restart. This covers links, `/download` and files sent to the Bot. The Bot also applies the matching chat's `download_filter` when the source is visible. A filter in the command can narrow the results further.

**Can't open the web app?** Check the port printed at startup. Inside a bridge container, `127.0.0.1` points to the container itself. See [networking](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN) for host proxies.

**Asked to sign in again?** Sign in once when migrating from a 2.x user session. If a 3.x deployment loses its session after a rebuild, check the OS user, profile directory and key. [Check your platform](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN)

## Contributing

[Report a bug](https://github.com/tangyoha/telegram_media_downloader/issues) or submit a pull request. See the [contributing guide](./.github/CONTRIBUTING.md) for development and test instructions and read the [code of conduct](./.github/CODE_OF_CONDUCT.md).

## Sponsor

[PayPal](https://paypal.me/tangyoha?country.x=C2&locale.x=zh_XC)

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=tangyoha/telegram_media_downloader&type=Date)](https://star-history.com/#tangyoha/telegram_media_downloader&Date)
