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

### Download filters and task details (v3.0.3)

In **New task**, choose a single message or an entire channel. Open **Download filter** to pick a preset or edit conditions. The preview uses sample files. The rule applies to this task only. Use channel or bot settings for a persistent rule. A whole-channel scan requires confirmation, leaves configured channel checkpoints alone and does not resume automatically after a restart.

Open **Filtered out** in task details to search by reason, filename or message ID, view the original, export CSV or download up to 20 selected messages. Global media and format restrictions still apply. Editing a filter in task details prepares a new task for confirmation.

With web management enabled, `sessions/user-v2.db` stores download history per account. Results include the message ID, date, topic, filename, relative path, size, outcome and filter conditions. With `hide_file_name` enabled, new entries omit filenames and paths. The UI hides both fields in prior results and disables archive browsing. Original text is fetched from Telegram on demand and may become unavailable. History expires 30 days after the last update. Clearing an inactive task in download history leaves files and progress intact.

Configured tasks list temporarily unavailable messages as pending retries and continue scanning. The next run reads them again and reapplies the filters. If a scan stops or fails midway, messages it had received but not handled are kept in `sessions/user-v2.db` for the next run, under their account, source and destination. Raising the start ID, or changing the source or destination, discards the ones it had not started on. Pending retries are kept whatever the start ID is. Local downloads record the pending count in download history. Configured forwarding shows it in the current task queue. Manual Web and Bot tasks leave configured retries unchanged.

For a manual forward, Web and Bot check known album members within the selected range. If one is missing, the task lists the missing IDs and stops before sending that group. Earlier deliveries remain in place. You can retry when the messages are available. Selecting one photo does not require access to the rest of the album.

Configured forwarding and listeners wait for missing members within the requested range. If part of an album is already confirmed as delivered, only the remaining members are sent. When a send result cannot be confirmed, configured forwarding continues with other messages. That group is not a retry and is never sent again automatically. The task keeps reporting an error until you check the destination and settle the result. Two unconfirmed groups in a row stop the run. Only messages actually read and accepted by the filters can be sent. Configured forwarding continues with other messages. Web and Bot listeners keep their cursor before the incomplete group and retry on later polls. Pending retries, album members and scan progress are stored together in `sessions/user-v2.db`. `data.yaml` is an exported copy, and you can still add or remove `ids_to_retry` there without editing the other fields. An album member that was filtered out, or removed from that list, is not forwarded later because the filter was relaxed or the album gained a member. To handle it again, move the start back before it. Keep both files and `config.yaml` when moving or backing up an instance.

When a configured download needs an album caption, the same database keeps the IDs of the caption source and the messages that depend on it. It stores no caption text for this purpose. If the source becomes unavailable, affected files wait for a retry. The app checks the current caption when the source returns.

The `end_message_id` limit also applies to earlier retries. Lowering it keeps out-of-range items pending until you raise the limit again. Album uploads wait for all known members. The app reads each message and checks its source and album before processing it, then clears the entry when the group completes. Local downloads use the message's own caption for filters and file names. If it is empty, the app looks for the nearest earlier caption in the same album and topic, then the first later one. Both `caption` and `message_caption` read that text. Looking up a caption never queues the other files.

New retries store the numeric source and destination in `retry_route` in `data.yaml`. A null destination indicates a local download. Pending album uploads retain the album ID even if only one member was visible. Switching either peer or changing to downloads only pauses the rule until the original route is restored. Legacy plain `ids_to_retry` lists follow the current configuration. For old `retry_albums` without a route, stop the app and back up `data.yaml`. Confirm both original IDs before adding `retry_route: [numeric_source_id, numeric_destination_id]` to the matching chat entry. Leave it paused if unsure. If all members of a legacy album are unavailable, new albums wait until the original group can be identified. Standalone messages can still go through.

`caption` filters read the original caption, including URLs and line breaks. File names still replace unsafe path characters. Update any expressions that relied on underscores replacing punctuation.

An rclone dry run does not count as a successful upload. The app skips existing targets even when the environment sets `RCLONE_NO_CHECK_DEST`. Avoid conflicting remote types in the configuration file and environment. With deletion enabled, the app keeps the original and reports an upload failure if the destination points to the source or it cannot verify a separate copy.

### Forum topic selection and archiving

Choose an entire channel in the new download dialog and enter a forum group. Search topics by name or ID and select across pages. Enter `2026` to match titles containing those digits as well as topic ID 2026. Enter `#2026` to look up the ID alone. All topics are included by default. Combine a selection with other download filters. If Telegram cannot list topics, enter IDs manually. Single messages use their source topic.

Each Web download keeps the directory order and topic naming mode confirmed at creation, even if you later change the defaults. Enable topic folders for one task, or change the default layout in settings. Topic folders are off by default. This example produces paths such as `Photography/Landscapes (42)/2026_12/`. Ordinary channels skip the topic level.

```yaml
file_path_prefix: [chat_title, topic, media_datetime]
topic_folder_format: title_id
```

- Use `title_id` for title and ID, `title` for title alone with an ID on collision, or `id` for `Topic_42`. Missing titles fall back to the ID.
- Filtered messages do not reserve folders. The journal remembers the first assigned folder per account, group, topic and naming mode. Renamed topics reuse their folder. Changing mode or layout leaves existing files in place.
- Folder names are checked across modes within each account and group. If another topic already owns `Topic_42` in an older journal, ID mode assigns topic 42 a separate folder such as `Topic_42 (42)`. If older records already assign a folder to multiple topics, downloads to that folder fail. Retry with another naming mode.
- Select a topic in task details to inspect its results. The archive browser lists saved and verified existing files from that task's receipts. It never scans the disk. Paths for filtered or failed items are projections. Clearing history preserves files and folder assignments.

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
