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

> [Download 3.0.4](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.4) for Windows, Linux and macOS or [install with Docker](#docker). New installations create their own configuration on first launch.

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

Pick one option for a fresh install. Access is local by default. The Windows desktop app lets you set a web password on first launch. Fresh command-line, Docker and browser-disabled installs generate an **8-character random password**. If you have an existing setup, [follow the upgrade guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) to keep your settings, progress and sessions.

### Windows

Download the [Windows x64 ZIP](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/telegram-media-downloader-3.0.4-windows-x64.zip), verify it and extract the entire archive to a writable folder. Double-click **`tdl.exe`** and keep its console open.

- **Fresh installs** open a setup page in your browser. Enter a web password of at least 8 characters twice. Choose **Save and continue** to go straight to Telegram setup. Use a separate password for Telegram two-step verification.
- **Interrupted setup** can be resumed by restarting `tdl.exe`. The setup link expires after 10 minutes. If the browser cannot open automatically, use the address and configuration path printed in the console to unlock with the temporary password. You can change it in Settings and restart to apply the change.
- **Existing installs or forgotten passwords** use the password already in `config.yaml`. Open the file beside `tdl.exe` in Notepad or use the exact path printed in the console. Copy the value of `web_login_secret` without the surrounding quotes. Keep the file private.

[Download and verify the Windows bundle](https://github.com/tangyoha/telegram_media_downloader/wiki/Windows-EN) · [Sign in and download](#first-download)

<details>
<summary>Verify the ZIP with SHA256SUMS in PowerShell</summary>

Save [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/SHA256SUMS) beside the ZIP and run this before extracting.

```powershell
$zip = 'telegram-media-downloader-3.0.4-windows-x64.zip'
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$entry = @(Get-Content -LiteralPath .\SHA256SUMS | Where-Object { $_.EndsWith("  $zip") })
if ($entry.Count -eq 1 -and $entry[0] -eq "$hash  $zip") { 'SHA-256 OK' } else { throw 'SHA-256 mismatch' }
```

</details>

### Linux and macOS

The archives include Python and the Rust worker. Choose your package below and download [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/SHA256SUMS). [Check your architecture and installation steps](https://github.com/tangyoha/telegram_media_downloader/wiki/Native-Packages-EN)

| System | x64 (Intel or AMD) | ARM64 |
| --- | --- | --- |
| Linux, glibc 2.28+ | [linux-x64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/telegram-media-downloader-3.0.4-linux-x64.tar.gz) | [linux-arm64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/telegram-media-downloader-3.0.4-linux-arm64.tar.gz) |
| macOS | [macos-x64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/telegram-media-downloader-3.0.4-macos-x64.tar.gz) | [macos-arm64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.4/telegram-media-downloader-3.0.4-macos-arm64.tar.gz) (Apple Silicon) |

macOS archives have no Apple Developer ID signature or notarization. In a new writable directory, set `archive` to the actual filename.

```sh
archive='telegram-media-downloader-3.0.4-linux-x64.tar.gz'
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

For a new installation, save the [quick setup file](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.4/docker/quick.yaml) as `docker-compose.yaml` in an **empty directory**. Use Docker Compose v2 to pull the 3.0.4 image. For an existing deployment, [follow the upgrade guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN#docker).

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

1. **Unlock the web app.** If you just set a password, skip to the next step. Otherwise, open the address shown at startup and enter the web password (`web_login_secret`).
2. **Sign in to Telegram.** Enter your own [API ID and API Hash](https://my.telegram.org/apps) in Settings. On your phone, open Telegram → Settings → Devices → Link Desktop Device and scan the QR code, or sign in with your phone number.
3. **Paste a link.** Create a download task. Try this [public document](https://t.me/minios_news/354). Look in `downloads/` when the task completes.

Leave `chat: []` for individual links. The app saves your Telegram authorization. Usually you only need to unlock the web app after a restart. [Step-by-step guide](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download-EN)

### Download filters and task details (v3.0.3)

In **New task**, choose a single message, or an entire channel or group. Open **Download filter** to pick a preset or edit conditions. The rule applies to this task only. Use channel or bot settings for a persistent rule. For an entire channel or group, a message link starts at that message. Clear **First message ID** to start at the first one. A whole-channel scan requires confirmation and leaves configured channel checkpoints alone. An unfinished one continues after a restart.

**When a channel has new messages**, choose **Check for new messages** on its finished task. It downloads only what is new and retries files that failed, without a restart. To do this automatically, turn on **Keep downloading new messages** in the new task. Channel rules in settings have the same switch, stored as `keep_downloading: true` in the `chat` entry. It does not apply to entries with an `end_message_id` or an upload target. Checks run every 10 minutes by default. Change this under **Settings → Channel tasks** or with `check_interval_minutes` at the top level. Nothing is checked while the app is closed, and the next start catches up. Without the web page and the Bot, the app normally exits when everything is done. With a channel that keeps downloading, it keeps running. Stop or remove a task that you no longer need. Downloaded files stay.

Open **Filtered out** in task details to search by reason, filename or message ID, view the original, export CSV or download up to 20 selected messages. Global media and format restrictions still apply. Editing a filter in task details prepares a new task for confirmation.

With web management enabled, `sessions/user-v2.db` stores download history per account. Results include the message ID, date, topic, filename, relative path, size, outcome and filter conditions. With `hide_file_name` enabled, new entries omit filenames and paths. The UI hides both fields in prior results. Original text is fetched from Telegram on demand and may become unavailable. History expires 30 days after the last update. Clearing an inactive task in download history leaves files and progress intact.

Since v3.0.5, the checksum of each new file is kept in `receipts.db` in the engine profile, and no more `.sha256` files are added to the download folder. The receipts already in `.tdl-meta/` at the download root or beside the media stay valid and are never changed. Leave them in place, together with partial downloads. Stop the app before a backup and keep both the engine profile and the download folder. If a revoked login makes you start with a new profile, copy `receipts.db` from the old one first. Otherwise downloading existing files again fails instead of skipping them. After going back to v3.0.4, no file is lost, but the older engine does not know the new checksums. Downloading the same files again then fails instead of skipping them.

Progress and unfinished messages are kept in `sessions/user-v2.db`. Each page of messages is recorded before any work on it, and a message is removed once it is finished. Whatever was interrupted, failed to download or was refused stays there while other messages continue. A failure is tried twice more in the same run and then left for the next one. Listeners keep trying on later polls. Filters are applied when a message is handled, so retries follow the current rule.

`last_read_message_id` is where a task starts, and the app never rewrites it. After you change it, the task reads again from the new position and still handles what was unfinished. Messages after `end_message_id` are not handled, and recorded ones stay until you raise the limit. Manual forwards and whole-channel Web or Bot downloads keep their own progress. They never change the progress of a configured task. Web downloads, single or whole-channel, continue after a restart. Manual forwards and whole-channel Bot downloads do not. Tasks that send to the same destination share delivery receipts, so a confirmed message is not sent again. A whole-channel task ends after its last file. A channel that keeps downloading retries a broken file less and less often, at least once a day. **Check for new messages** retries it at once.

Albums are handled as a group. A known member that cannot be read, or a file that cannot be downloaded for an upload, holds its album for three attempts. Then the available members are handled, and the missing ones follow separately when they return. A listener leaves an album at the end of a channel for one more round, about a minute. An interrupted album starts over as a whole when forwarding, without members already confirmed as delivered. If the destination does not accept one of the messages or its caption, the messages are sent one by one. A busy engine, a timeout, a rate limit or a refusal without a reason keeps the group together for a later attempt.

**A send without an answer pauses that message for review.** It may have arrived, so the app does not send it again after a restart or from another task with the same account, source, destination and topic. The task shows `send_review`. Once a member of an album is uncertain, the app no longer sends the others that are not confirmed. Other messages continue. After two sends in a row without an answer, the rest wait for the next poll or run.

**Telegram uploads always keep local files.** The old `after_upload_telegram_delete: true` option is ignored with a startup warning. You can remove this option from `config.yaml`. The cloud drive settings are independent.

**Review paused messages**　Stop the app. Back up `sessions/`, the engine profile (normally `~/.telegram_media_downloader/default/`) and the matching key. Docker users should back up `/app/sessions`, `/state` and `/keys`. Then list the sends that need a review. Standalone users replace `python -m tmd_grammers.reconcile` with `./tdl --reconcile-delivery`, or `./tdl.exe` on Windows.

```console
python -m tmd_grammers.reconcile sessions/user-v2.db
```

- Only lines with `review: true` need a check. Look for each `source_id` of `messages` in the destination chat, using `source`, `target` and `topic`. The output describes your chats, so keep it private.
- If **all of them arrived**, add `--operation OP --confirmed 5008 5009` with the destination message IDs in the order of `messages`. `OP` is the `operation` of that line.
- If **none of them arrived**, add `--operation OP --verified-absent`. The next run sends the messages again, with any edits made since then.
- If only some arrived, or the command answers `receipt_conflict`, keep the record. Use `skip_message_ids` below to give the messages up.
- A line with `active: true` needs a normal start of the app first, so that the engine can check it. If it stays `active`, the engine cannot read its own record. Skip all of its `messages` as described below.

To give up messages, add `skip_message_ids: [message_id, message_id]` to the chat entry in `config.yaml`. Every scan, forward and listener that reads this chat skips them, and so do single-link downloads. Their unfinished records are cleared, and other members of the same album are handled as usual. To handle one again, remove it from the list and move the start back before it.

Each rule keeps its progress per source and destination. Another destination is a new task that starts at `last_read_message_id` and never receives what the former one left unfinished. Stopping a listener deletes its progress, and adding it again starts at the latest message.

Album members share a caption. Downloads use the message's own caption, then the nearest earlier one in the album, then the first later one. Both `caption` and `message_caption` read that text. Album captions are stored temporarily so that filters still work if the captioned message becomes unreadable, and are deleted with the finished message. Other members seen while reading an album are handled only if they are within the range of the task.

If a source forbids forwarding, forwards and listeners download its messages first and send them as new ones, without showing the source. This happens on its own, is slower, and leaves the files on disk. Only the media types and formats enabled in the download settings are sent, up to about 2 GB per file, or 4 GB with Telegram Premium. Self-destructing messages are still refused. The owner of the source chose this restriction, so make sure that you may republish the content.

Replacing the username in `chat_id` with the number of the same chat keeps the progress of that rule. A listener stops after three attempts if the destination does not accept a kind of message, and tries again after a restart.

When upgrading from v3.0.2 or earlier, the first run of each chat imports `ids_to_retry` from `data.yaml` once. The file is not imported again or written after that. To handle certain messages again at any time, add `ids_to_retry: [message_id]` to the chat entry in `config.yaml` and restart. The app records them, removes the entry from the file, and does not resend what is confirmed as delivered. If `data.yaml` is damaged, chats that have not run yet stop until you repair or remove it. The old file does not say where those messages were meant to go, so do not change the destination during the upgrade. Back up `config.yaml`, `data.yaml` and `sessions/user-v2.db` before upgrading or moving an instance.

`caption` filters read the original caption, including URLs and line breaks. In a regular expression, `.` also matches a line break. File names still replace unsafe path characters. Update any expressions that relied on underscores replacing punctuation.

An rclone dry run does not count as a successful upload. The app skips existing targets even when the environment sets `RCLONE_NO_CHECK_DEST`. With deletion enabled, the app deletes the original after it has uploaded a new copy and checked it. If the remote already had the same file, the app keeps the original.

### Forum topic selection and archiving

Choose **Entire channel or group** in the new download dialog and enter a forum group. Search topics by name or ID and select across pages. Enter `2026` to match titles containing those digits as well as topic ID 2026. Enter `#2026` to look up the ID alone. All topics are included by default. Combine a selection with other download filters. If Telegram cannot list topics, enter IDs manually. Single messages use their source topic.

When a task is limited to certain topics, only their messages are read, so the counts and `limit` leave out the rest of the group. The whole group is still read when the filter may match other topics, as with `topic_id != 42` or `topic_id == 42 or file_size > 1GB`, and when only a few messages are new.

Each Web download keeps the directory order and topic naming mode confirmed at creation, even if you later change the defaults. Enable topic folders for one task, or change the default layout in settings. Topic folders are off by default. This example produces paths such as `Photography/Landscapes (42)/2026_12/`. Ordinary channels skip the topic level.

```yaml
file_path_prefix: [chat_title, topic, media_datetime]
topic_folder_format: title_id
```

- Use `title_id` for title and ID, `title` for title alone with an ID on collision, or `id` for `Topic_42`. Missing titles fall back to the ID.
- In YAML, use `date_format: "%Y/%m"` for separate year and month folders. A date path with a drive, a root or a `..` component falls back to `%Y_%m`, so files stay in their download folder.
- Set `use_message_time: true` in YAML to use the time of the Telegram post as the modification time of new files, instead of the download time. Posts forwarded to the Bot use the original time. Existing files keep theirs. You can also switch this on in web settings under Downloads & filters.
- Filtered messages do not reserve folders. The journal remembers the first assigned folder per account, group, topic and naming mode. Renamed topics reuse their folder. Changing mode or layout leaves existing files in place.
- Folder names are checked across modes within each account and group, so two topics never share a folder.
- Select a topic in task details to inspect its results. Paths for filtered or failed items are projections. Clearing history preserves files and folder assignments.

## Guides

| What do you want to do? | Start here |
| --- | --- |
| Download a range of messages or filter by file type | [Batch downloads and filters](https://github.com/tangyoha/telegram_media_downloader/wiki/Download-Guide-EN) |
| Send tasks from a phone, forward or watch messages | [Bot setup and commands](https://github.com/tangyoha/telegram_media_downloader/wiki/Bot-Guide-EN) |
| Change folders, file names, queue settings or cloud uploads | [Configuration](https://github.com/tangyoha/telegram_media_downloader/wiki/Configuration-EN) · [rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) |
| Configure a proxy, enable remote access or troubleshoot HTTP 403 | [Networking](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN) |
| Migrate or resume interrupted tasks | [Upgrade to 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) · [Recovery](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery-EN) |

**Bot download notifications.** Set `bot_download_notifications: final` at the top level of `config.yaml` and restart to receive one result reply after each attachment, link or `/download` request finishes. The default `progress` mode replies first and keeps updating that message. If the reply cannot be sent, the download still starts. Telegram rate limits can delay or prevent notifications. The results stay available on the Web page. You can also switch this on in web settings under Bot & forwarding.

## FAQ

**How do I limit Bot downloads to 100 MB?** Set `bot_download_filter: "file_size <= 100MB"` at the top level of `config.yaml` and restart. This covers links, `/download` and files sent to the Bot. The Bot also applies the matching chat's `download_filter` when the source is visible. A filter in the command can narrow the results further.

**What about videos inside a rich text post?** TMD downloads one file from each post: the first video, audio or document, or the first photo if there is none. When you forward such a post to the Bot, your signed-in account reads the original in the source channel. If it can't, the Bot asks for the link or the file. Forwarding with `telegram_forward_mode: copy`, the default, sends only that file, without the text. Use `forward` to keep the whole post.

**Can't open the web app?** Check the port printed at startup. Inside a bridge container, `127.0.0.1` points to the container itself. See [networking](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN) for host proxies.

**Asked to sign in again?** Sign in once when migrating from a 2.x user session. If a 3.x deployment loses its session after a rebuild, check the OS user, profile directory and key. [Check your platform](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN)

## Contributing

[Report a bug](https://github.com/tangyoha/telegram_media_downloader/issues) or submit a pull request. See the [contributing guide](./.github/CONTRIBUTING.md) for development and test instructions and read the [code of conduct](./.github/CODE_OF_CONDUCT.md).

## Sponsor

[PayPal](https://paypal.me/tangyoha?country.x=C2&locale.x=zh_XC)

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=tangyoha/telegram_media_downloader&type=Date)](https://star-history.com/#tangyoha/telegram_media_downloader&Date)
