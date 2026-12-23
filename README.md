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

Save Telegram media to disk or cloud storage. Paste a message link into the web app, download a range of channel history from a configuration file, or send a link to your own bot.

**[🤖 Install with AI](#install-with-ai) · [Quick start](#quick-start) · [Sign in](#sign-in) · [Batch downloads](#batch-downloads) · [Bot](#bot) · [How the queue works](#how-the-queue-works) · [Upgrades and recovery](#upgrades-and-recovery)**

> [Telegram Media Downloader 3.0.0](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.0) uses [tmd-grammers 0.7.0](https://pypi.org/project/tmd-grammers/0.7.0/). The Windows bundle and Docker image include the engine.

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

![Task queue and download details in English, using sample data](./screenshot/task-queue-en.png)

**Web preview for the next release after v3.0.0.** The task queue fills the window. On desktop, you can scroll the list and task details independently while the toolbar stays in view.

The web app follows your browser language and supports English, Simplified Chinese, Russian and Ukrainian. You can switch languages in the upper right before or after signing in. Your choice stays in this browser. Select **Use browser language** to restore automatic detection.

| What you want to do | Where to start |
| --- | --- |
| Download a message, check progress, pause or resume | Open the web app and paste a message link into a new task |
| Select channels, message ranges or file types | Edit the `chat` list in `config.yaml` |
| Send links from your phone, forward messages or watch for new posts | Message your bot. You can also manage forwarding and listeners in the web app |

All three entry points share one Telegram user session. Rust handles user sign-in, message retrieval and media transfers. Python handles the queue, filters, file names, progress and cloud storage. The bot uses a separate Pyrogram session.

## Install with AI

Copy this prompt into an AI assistant with terminal access, such as Codex, Claude Code or Cursor.

```text
Please install and start https://github.com/tangyoha/telegram_media_downloader, detect my operating system and CPU architecture, follow the project README to choose the right installation method and install dependencies, preserve my existing configuration and data, enable the web interface (for a new install use the default 0.0.0.0:5000 binding and generate a random admin password), run the runtime check, then tell me how to open the web interface and retrieve the admin password locally so I can sign in to Telegram myself.
```

## Quick start

Choose [Windows](#windows), [Docker](#docker) or [a source checkout](#from-source). **When upgrading, back up and keep your existing `config.yaml` and `data.yaml`.**

For a new installation, copy the [configuration template](./examples/config.example.yaml) to `config.yaml` and the [retry state template](./examples/data.example.yaml) to `data.yaml` in your working directory. The Windows bundle includes both templates.

To sign in from a browser, put the following in `config.yaml`. Replace the placeholder with a unique random password of at least 12 characters. This password unlocks the web app. Keep it separate from your Telegram two-step verification password. An empty `chat` list prevents automatic history downloads at startup.

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
```

The web app is off by default. For bridge networking see [Docker](#docker). On native and host-networked installations it listens when enabled on all IPv4 interfaces (`0.0.0.0:5000`) unless configured otherwise. Visit [http://127.0.0.1:5000/](http://127.0.0.1:5000/) locally. On a trusted LAN, use the host’s private IPv4 address, for example `http://192.168.1.7:5000/`. **For local access only, add `web_host: 127.0.0.1`.**

For terminal use, leave `enable_web: false`, set up [batch downloads](#batch-downloads) and follow the sign-in prompts on startup.

### Windows

Download the [Windows x64 ZIP](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.0/telegram-media-downloader-3.0.0-windows-x64.zip) and [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.0/SHA256SUMS) into the same folder. Run this check in PowerShell from that folder. Extract the ZIP only if the check succeeds.

```powershell
$zip = 'telegram-media-downloader-3.0.0-windows-x64.zip'
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$expected = (Get-Content -LiteralPath .\SHA256SUMS -Raw).Trim()
if ($expected -eq "$hash  $zip") { 'SHA-256 OK' } else { throw 'SHA-256 mismatch' }
```

Keep the entire `tdl` folder together. On a new install, copy `config.example.yaml` and `data.example.yaml` to `config.yaml` and `data.yaml` inside `tdl` and configure them as above. Open PowerShell in `tdl`.

```powershell
.\tdl.exe --check-runtime
.\tdl.exe
```

After the check succeeds and the app starts, open the [local web app](http://127.0.0.1:5000/).

### Docker

#### Released 3.0.0 image with host networking

On Linux x86_64 or arm64, use Docker Compose v2 and the [v3.0.0 Compose file](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/docker-compose.yaml). Save it as `docker-compose.yaml`. Put `config.yaml` and `data.yaml` beside it **before** starting. For a new install, use the two templates above. The service uses `tangyoha/telegram_media_downloader:3.0.0` from Docker Hub.

Run these commands in that directory. Continue only if the pull succeeds and the runtime check passes.

```sh
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
```

#### Build this checkout with local bridge networking

This configuration is for local management on Docker Desktop and Linux. **Build it from this checkout. The 3.0.0 image predates the fix.** Prepare both YAML files and the admin password in the source directory. Keep the container defaults `web_host: 0.0.0.0` and `web_port: 5000`, and leave HTTPS proxy settings unset. Compose publishes to host loopback only. No relay container or Desktop host networking is needed.

For port 15000, add or update `TMD_WEB_PORT=15000` in the project’s `.env` file. Keep any other settings. The default host port is 5000. Compose reserves the port even when the web app is off.

```sh
docker compose config --quiet
docker compose build
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build
```

For this example, open [http://127.0.0.1:15000/](http://127.0.0.1:15000/) or check `/api/health`. Use the published port in the browser and on both ends of an SSH tunnel. For an existing custom container port, set `TMD_WEB_INTERNAL_PORT` in `.env` to match `web_port`, for example 8050.

- **Telegram proxy**. Omit it for direct connections. On a bridge, `127.0.0.1` points inside the container. For a proxy on the [Docker Desktop host](https://docs.docker.com/desktop/features/networking/networking-how-tos/#i-want-to-connect-from-a-container-to-a-service-on-the-host), set `proxy.hostname` to `host.docker.internal` and `proxy.port` to its actual port. On native Linux, uncomment `extra_hosts` in Compose and restrict the proxy to trusted clients on an interface reachable from the container. For a proxy on the same Compose network, use its service name and container port. Docker manages its image pull proxy separately.
- **HTTP 403**. Check the image, browser address, port and request source. Only local hostnames from container loopback or the single private IPv4 default gateway are accepted. Keep the host binding on `127.0.0.1`. The gateway alone cannot identify the original client. See [port publishing on older Docker engines](https://docs.docker.com/engine/network/port-publishing/#publishing-ports).
- **Host networking, direct LAN or HTTPS reverse proxy**. Start each command above with `docker compose -f docker-compose.host.yaml`. Use this file by itself. Existing host deployments can keep their network settings this way.

#### Upgrades and persistence

**Upgrading?** Keep the existing directory and Compose project name so the same volumes are mounted. Preserve your custom mounts and avoid `docker compose down -v`, which deletes project volumes.

For both host configurations, enable host networking on [Docker Desktop 4.34 or later](https://docs.docker.com/engine/network/drivers/host/#docker-desktop). Keep the volumes mounted at `/state`, `/keys` and `/app/sessions`, along with both YAML files and `downloads/` on the host. In host mode, use the host’s private IPv4 address on a trusted LAN. For remote access, use an [SSH tunnel or HTTPS reverse proxy](#remote-access).

For atomic replacement, keep both YAML files in one host directory. Replace the two single-file mounts with `./settings:/app/settings`, set `TMD_CONFIG_DIR=/app/settings` on the service, and use `/app/settings/config.yaml` in the terminal login command below. The existing single-file mounts also work. An interrupted write can leave a private recovery record in `/state`. Persist and protect this volume. If manual edits conflict with recovery, back up the files and recovery record before resolving the conflict. Use one writer per configuration.

<details>
<summary>First sign-in from a container terminal</summary>

With the web app disabled, run the following command before `docker compose up` and follow the prompts.

```sh
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml
```

</details>

### From source

Use CPython 3.11–3.15 and the [v3.0.0 source](https://github.com/tangyoha/telegram_media_downloader/tree/v3.0.0). Prepare both YAML files in the project root. Create a fresh environment with `python -m venv .venv` and activate it with `.\.venv\Scripts\Activate.ps1` in PowerShell or `. .venv/bin/activate` on Linux or macOS.

```sh
python -m pip install -r requirements.txt
python media_downloader.py --check-runtime
python media_downloader.py
```

`--check-runtime` checks the templates, web assets, Rust process, IPC handshake and encrypted storage in a temporary directory. It works offline without contacting Telegram.

#### Engine wheels

The source install fetches [tmd-grammers 0.7.0 from PyPI](https://pypi.org/project/tmd-grammers/0.7.0/#files) using the pin in [`requirements-rust.txt`](./requirements-rust.txt). Supported targets are Windows x64, Linux x86_64 and arm64 (glibc 2.28+), and Intel and Apple Silicon Macs (macOS 11+ and your Python version’s requirements). To install the `telegram-media-downloader` command, run `python -m pip install .` in the project root.

<details>
<summary>Developers testing an unpublished engine</summary>

Use a fresh environment. From the same reviewed [engine CI run](https://github.com/tangyoha/tmd-grammers/actions/workflows/ci.yml), download the `tmd-wheels` and `tmd-native` artifacts. Choose the wheel for your platform and the pinned version, then compare its SHA-256 with the entry in `tmd-native/SHA256SUMS`. Place only that wheel in `wheelhouse/`.

```sh
python -m pip install -r runtime-requirements.txt
python -m pip install --only-binary=:all: --no-index --find-links=wheelhouse -r requirements-rust.txt
```

For a local Docker build, use the Linux wheel for the container architecture and run `docker compose build --build-arg TMD_WHEEL_SOURCE=candidate` from the source checkout.

</details>

## Sign in

1. Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/) and enter your web password. On first use, enter your [API ID and API Hash](https://my.telegram.org/apps) in Settings. If needed, configure a proxy on the sign-in page.
2. The **QR code** loads automatically and refreshes before expiry while the QR page is active. On your phone, go to Telegram → Settings → Devices → Link Desktop Device. For **phone sign-in**, enter your number with the country code and get the code through the channel Telegram specifies. Both methods support two-step verification.
3. Create a download task and paste a message link you can access. Select the task to see its details, pause or resume.

Locking the web app ends the current browser session. The saved Telegram authorization survives restarts. Run one instance per profile. Use the original Windows account on Windows. On Unix, back up the private profile and its matching key together.

### Remote access

Direct HTTP access defaults to loopback and private IPv4 networks (`10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16`). Use the host’s numeric private IPv4 address on a LAN. HTTP leaves passwords, verification codes and session cookies unencrypted. Use it only on trusted networks and restrict inbound traffic with a firewall.

Set `web_host: 127.0.0.1` on native or host-networked servers. Keep the default container bind for bridge networking. Open an SSH tunnel on your computer and visit the local address.

```sh
ssh -N -L 5000:127.0.0.1:5000 user@server
```

With an HTTPS reverse proxy configured, the app only accepts requests from trusted proxies. Set `web_public_origin` to a fixed external address such as `https://downloads.example.org`. Limit `web_trusted_proxies` to the actual proxy addresses, for example `["127.0.0.1/32"]`. Have the proxy overwrite `Host` with the external host and any non-default port, and set `X-Forwarded-Proto` to `https`. Keep the HTTP port off the public internet.

## Batch downloads

To download only the document in [MiniOS News message 354](https://t.me/minios_news/354), replace `chat: []` with the list below and keep your sign-in settings. Both endpoints are inclusive. Set `end_message_id: 0` to read through the latest message.

```yaml
chat:
  - chat_id: minios_news
    last_read_message_id: 354
    end_message_id: 354
media_types: [document]
file_formats:
  document: [all]
```

- `chat_id` accepts a public username, a signed numeric ID or `me` for Saved Messages. Use `limit` to bound each history scan and `download_filter` for [filter expressions](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter).
- The app updates the read position and `data.yaml`. Keep the saved progress and retry list. To download and re-upload to another chat, set `upload_telegram_chat_id` on that `chat` entry.
- Omit `proxy` or set it to `null` for a direct connection. If you use a proxy, replace the host and port below with an address the app can reach. See [Docker](#docker) for bridge networking.

```yaml
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 7897
```

Sign-in, downloads, reconnects and the bot share the same proxy. Supported schemes are `socks5`, `socks4` and `http` (CONNECT). Add `username` and `password` as needed. SOCKS4 supports only a user ID. The legacy `py_proxy` field is still accepted. Resolve conflicts between the two fields before starting.

## Bot

Set `bot_token`, `api_id` and `api_hash`. Leave `chat: []` for bot-only use. By default, only the signed-in user can issue commands. Use `allowed_user_ids` to grant access to other users. On Python 3.15 the bot uses a pure Python crypto implementation.

| Send to the bot | Result |
| --- | --- |
| A message link | Download the media in that message |
| `/download https://t.me/minios_news 354 354` | Download an inclusive range |
| `/forward` · `/listen_forward` | See how to forward history or watch for new messages |
| `/stop` · `/help` | Stop a task or list available commands |

<details>
<summary>See a bot example</summary>

![Bot example](./screenshot/bot.gif)

</details>

## How the queue works

**One file downloads at a time. Ready tasks take turns after each file.** Suppose A saves files locally and B downloads files for re-upload. When both have work ready, the order can be `A1 → B1 → A2 → B2`. If B1 is still uploading and B2 is not ready, A can download another file.

- A file keeps its turn through retries. A new task waits for that turn to finish. Once a manual pause takes effect, another task can run. Resuming puts the paused task back in line.
- Copying or forwarding messages directly takes no download turn. For album re-uploads, members take individual download turns and are sent together.
- Scheduling is automatic. The optional `max_download_task` limits queued files **per task**, excluding the active file. The cap is 4 in `priority` mode and 1 in `single` mode. `max_concurrent_transmissions` caps engine connections at up to 8. Both settings take positive integers.
- Existing configurations can keep `drop_no_audio_video` for compatibility. Downloads and forwards ignore this setting and still include silent videos.

<details>
<summary>Paths, file names, media types and cloud storage</summary>

Copy only the settings you need from the [full example](./examples/config.full.example.yaml). The web app writes only explicit changes and leaves defaults out of your file. Blank secret fields preserve existing values. Reload if the file changed during editing, and restart the app when prompted.

| Setting | Purpose |
| --- | --- |
| `media_types`, `file_formats` | Select media types and extensions. Use a non-empty list for each explicit format rule. `[all]` accepts all formats |
| `save_path`, `file_path_prefix` | Set the root and order subdirectories using `chat_title`, `media_datetime` and `media_type` |
| `file_name_prefix`, `file_name_prefix_split` | Combine `message_id`, `file_name` and `caption` with the default separator `" - "` or your own |
| `date_format`, `enable_download_txt` | Set the [date format](https://docs.python.org/3/library/datetime.html#strftime-and-strptime-format-codes) and optionally save message text |
| `telegram_forward_mode`, `forward_limit` | Use `copy` or `forward`. The default limit is 33 per minute |
| `web_host`, `web_port`, `hide_file_name` | Configure the bind address, port and file name visibility |
| `language`, `log_level` | Choose `EN`, `ZH`, `RU` or `UA` for downloader and bot messages and set log verbosity. Web language is independent |

Under `upload_drive`, enable `enable_upload_file` and set `remote_dir` and `upload_adapter`. Choose [rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) (check `rclone_path`) or install the optional `aligo` dependency. `before_upload_file_zip` creates archives in a private temporary directory. `after_upload_file_delete` defaults to off and only removes files after confirmed uploads. rclone keeps the local copy if it cannot verify a remote file with the same name.

</details>

## Upgrades and recovery

1. **Stop the app and back up** the configuration, progress, profile and key, bot session, delivery journal and downloads, including hidden `.tdl-*` files. When migrating from a Pyrogram user session, move `media_downloader.session` and its SQLite sidecars aside and sign in again. Set `telegram_user_id` to restrict which account can sign in.
2. Recognized legacy `download_engine` and `telegram_backend` values are preserved. Rust handles user operations. Replace the retired `telegram_schedule: legacy` with `priority` or `single`.
3. **Telegram re-uploads now keep local copies by default.** Older versions cleaned up files when `after_upload_telegram_delete` was omitted. To keep that behavior, explicitly set the YAML boolean `true`. Cleanup runs after confirmed delivery. Cloud storage has a separate cleanup setting.

### What resumes after a restart

Keep the same Telegram account, session directory and download folder. The downloader restores unfinished single-message local downloads created in the Web UI, fetches the message again and lets Rust verify existing parts. For downloads started before this feature, submit the link once more.

- An individual or global pause leaves unfinished Web downloads paused individually after restart. Resume them from Tasks. Completed and stopped jobs stay closed.
- A changed source, attachment, output folder or naming rule can block automatic recovery. Review the current settings before retrying, or remove the task to leave its files in place.
- Cloud-enabled downloads and one-time forwards are excluded. Bot and YAML jobs follow their existing workflows. Listener rules are saved separately.

<details>
<summary>Delivery conflicts, listeners and older files</summary>

- If you see `operation_payload_mismatch`, the item conflicts with an existing delivery record. The app skipped sending it again. Check the destination and the original delivery method. Do not clear the delivery history. A different method or content for the same source and destination may trigger this check. The conflicting upload keeps its local file.
- Review existing filters containing dates in filenames. Older versions may have changed a saved expression irreversibly. Restoring operator access pauses rules that form a cycle and retains their cursors. Remove conflicting rules with `/stop` before restarting or registering again.
- Oversized copies and uploads fail explicitly. Review the original text, entities and suffix. After a title change only a verified, confirmed delivery can be reused. For a legacy record with a conflicting path, verify the receipt and restore the original path. Keep the journal to avoid duplicate sends.
- Keep hidden `.tdl-*` files with downloads. Older files without an ownership receipt remain on disk after upload. A direct Bot attachment with an existing file of the same size is downloaded into private staging for comparison. Identical bytes are skipped and a content conflict leaves the existing file untouched.

</details>

<details>
<summary>Docker storage without atomic rename or hard links</summary>

Linux first tries an exclusive rename for downloads and checksums. If unavailable, it can publish via a hard link in the same directory. If neither is supported, stop the service, back up and migrate existing files and checkpoints, then use `docker compose -f docker-compose.yaml -f docker-compose.media.yaml` for every Compose command. The optional named volume does not import the old directory. If an interruption leaves multiple links, stop and verify the file identities and hashes before recovery.

</details>

## Contributing

Read our [contributing guidelines](./CONTRIBUTING.md) and [code of conduct](./CODE_OF_CONDUCT.md). After editing the [React frontend](./frontend), run `npm ci --ignore-scripts` and `npm run build` there. Set `Q_BROWSER` to Chrome and `PYTHON` to an interpreter with the app dependencies, then run `npm test` for isolated browser tests.

## Sponsor

[PayPal](https://paypal.me/tangyoha?country.x=C2&locale.x=zh_XC)

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=tangyoha/telegram_media_downloader&type=Date)](https://star-history.com/#tangyoha/telegram_media_downloader&Date)
