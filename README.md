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
  Support: <a href="https://github.com/tangyoha/telegram_media_downloader/discussions">Discussions</a>
  <span> & </span>
  <a href="https://t.me/TeegramMediaDownload">Telegram Community</a>
</h3>

<br />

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

## 3.0.0 release candidate

Start downloads, forward messages or listen for new ones in the Web UI. You can also run channel rules from `config.yaml` or send commands and links to the Bot. All three share one Rust user session. Python handles rules, naming, progress and cloud uploads. Pyrogram handles only the Bot. This candidate requires [tmd-grammers](https://github.com/tangyoha/tmd-grammers) `0.7.0`.

## Installation

- On Windows x64, extract the entire `tdl` directory and run `.\tdl.exe --check-runtime` there. Use `.\tdl.exe` in place of `python media_downloader.py` below.
- Use CPython 3.11 through 3.15. Wheel targets are Windows x64, Linux x86_64 and arm64 with glibc 2.28 or later, and macOS Intel and Apple Silicon with macOS 11 or newer subject to interpreter requirements. Verify `SHA256SUMS` and put the [matching engine wheel](https://github.com/tangyoha/tmd-grammers#installation) in `wheelhouse/`.
- Run `python -m venv .venv`. Activate with `.\.venv\Scripts\Activate.ps1` in PowerShell or `. .venv/bin/activate` on Linux and macOS.

```console
python -m pip install -r runtime-requirements.txt
python -m pip install --only-binary=:all: --no-index --find-links=wheelhouse -r requirements-rust.txt
python media_downloader.py --check-runtime
```

The offline check exercises templates, Web assets, worker, IPC handshake and encrypted storage in a temporary directory. After the engine ships, use `python -m pip install -r requirements.txt`. Installing with `python -m pip install .` also provides the `telegram-media-downloader` command.

## Configuration and execution

For a new installation copy the [configuration](examples/config.example.yaml) and [progress](examples/data.example.yaml) templates to `config.yaml` and `data.yaml` in the working directory. The Windows bundle places these in `tdl`. Back up existing settings and progress before upgrading.

### Browser sign-in

Web access is off by default. For a new instance, start with this `config.yaml` and replace the placeholder with a separate random management password of at least 12 characters. An empty `chat` list prevents automatic history downloads.

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
```

1. Run `python media_downloader.py` or `.\tdl.exe` from this directory. For containers see Docker below. Open the [local Web UI](http://127.0.0.1:5000/) and unlock it with your management password.
2. Enter your [Telegram API ID and API Hash](https://my.telegram.org/apps) in Settings. You can configure the proxy from the sign-in page. Scan the QR code using Telegram on your phone under Settings → Devices → Link Desktop Device. Alternatively, enter your phone number with its country code and check the delivery channel shown for your code. Both paths support Telegram's two-step password.
3. Create downloads, forwarding jobs or listeners from Tasks. Locking the page ends the browser session only. Restarting the downloader reuses the Telegram authorization. Run one instance per profile. Use the same Windows account or keep the private Unix profile and matching key together.
4. Settings saves only your edits. Defaults stay in memory. Leave masked fields empty to keep existing secrets. If the file changes on disk, reload before editing. Restart the downloader when prompted. See the [full template](examples/config.full.example.yaml) for additional options.

Plain HTTP is restricted to loopback. For a remote server run `ssh -N -L 5000:127.0.0.1:5000 user@server` on your computer and open the local Web UI. For a TLS reverse proxy, pin `web_public_origin` to an exact origin such as `https://downloads.example.org` and `web_trusted_proxies` to the actual proxy addresses, for example `["127.0.0.1/32"]`. Overwrite `Host` with the public hostname and any non-default port and `X-Forwarded-Proto` with `https`. Keep the HTTP port private.

### Resume a Web download after a restart

Keep the same Telegram account, session directory and download folder. The downloader restores unfinished single-message local downloads created in the Web UI, fetches the message again and lets Rust verify existing parts. For downloads started before this feature, submit the link once more.

- An individual or global pause leaves unfinished Web downloads paused individually after restart. Resume them from Tasks. Completed and stopped jobs stay closed.
- A changed source, attachment, output folder or naming rule can block automatic recovery. Review the current settings before retrying, or remove the task to leave its files in place.
- Cloud-enabled downloads and one-time forwards are excluded. Bot and YAML jobs follow their existing workflows. Listener rules are saved separately.

### Batch downloads and terminal sign-in

This example selects [MiniOS News message 354](https://t.me/minios_news/354). The range includes both endpoints. Set `end_message_id: 0` for an open-ended range. Omit `proxy` for a direct connection.

```yaml
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 7897
chat:
  - chat_id: minios_news
    last_read_message_id: 354
    end_message_id: 354
media_types: [document]
file_formats:
  document: [all]
```

With the Web UI off, run `python media_downloader.py` in a terminal. Supply [API credentials](https://my.telegram.org/apps), phone number, code and two-step password when prompted. Use `telegram_user_id` to pin an account. Check existing credentials, keys and processes if the profile is bound, damaged or busy.

- `chat_id` accepts a username, signed numeric ID or `me` for Saved Messages. Use `limit` to bound history and `download_filter` for [filters](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter). Keep the updated cursor and retry lists.
- For Bot mode set `bot_token`, `api_id` and `api_hash`. Use `chat: []` for Bot-only operation. Only the owner is allowed by default. The Bot has a separate session. On Python 3.15 it uses pure Python encryption.
- Set `proxy.scheme`, `hostname`, `port` and optional `username` and `password` as on master. SOCKS4 accepts a user ID only. SOCKS5 and HTTP CONNECT also support password authentication. Sign-in, downloads, reconnects and the Bot use this setting. Use `null` or omit it to connect directly. Legacy `py_proxy` is accepted unless the two settings conflict.
- Recognized older `download_engine` and `telegram_backend` settings are preserved. User operations use Rust. Replace the retired `telegram_schedule: legacy` with `priority` or `single`. Stop the app and back it up. Move aside `media_downloader.session` and its SQLite sidecars. Keep the Bot session, journal, progress and downloads.

### Upgrade and recovery

- `after_upload_telegram_delete` accepts YAML booleans only. Telegram reuploads now keep the local copy by default. Earlier versions deleted it when this option was omitted. Set `true` to clean up after a confirmed upload. Existing explicit `true` and `false` values still apply. Cloud uploads use a separate cleanup option.
- `operation_payload_mismatch` This item conflicts with an existing delivery record and was not sent again. Check the destination and the original delivery method. Do not clear the delivery history. A different method or content for the same source and destination may trigger this check. The conflicting upload keeps its local file.
- Review existing filters containing dates in filenames. Older versions may have changed a saved expression irreversibly. Restoring operator access pauses rules that form a cycle and retains their cursors. Remove conflicting rules with `/stop` before restarting or registering again.
- Oversized copies and uploads fail explicitly. Review the original text, entities and suffix. After a title change only a verified, confirmed delivery can be reused. For a legacy record with a conflicting path, verify the receipt and restore the original path. Keep the journal to avoid duplicate sends.
- Keep hidden `.tdl-*` files with downloads. Older files without an ownership receipt remain on disk after upload. A direct Bot attachment with an existing file of the same size is downloaded into private staging for comparison. Identical bytes are skipped and a content conflict leaves the existing file untouched.

## Docker

Use Compose v2 on Linux. Prepare both YAML files and the matching manylinux wheel. Enable Web access as above and start the container.

```console
docker compose build --build-arg TMD_WHEEL_SOURCE=candidate
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
```

For terminal sign-in, disable Web and run `docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml` interactively before `up`. Compose uses host networking. Select a proxy reachable in that namespace. Docker Desktop needs host networking enabled. Preserve `/state`, `/keys` and `/app/sessions` volumes. Back up the profile, keys, configuration and progress before upgrades. Once the engine is released, the default build installs the pinned version from PyPI.

Linux first tries an exclusive rename for downloads and checksums. If unavailable, it can publish via a hard link in the same directory. If neither is supported, stop the service, back up and migrate existing files and checkpoints, then use `docker compose -f docker-compose.yaml -f docker-compose.media.yaml` for every Compose command. The optional named volume does not import the old directory. If an interruption leaves multiple links, stop and verify the file identities and hashes before recovery.

## Additional options

- **media_types** - Type of media to download, you can update which type of media you want to download it can be one or any of the available types.
- **file_formats** uses runtime defaults when omitted. Use non-empty lists for enabled types. `[all]` matches every extension.
- **save_path** - The root directory where you want to store downloaded files.
- **file_path_prefix** - Store file subfolders, the order of the list is not fixed, can be randomly combined.
  - `chat_title`      - Channel or group title, it will be chat id if not exist title.
  - `media_datetime`  - Media date.
  - `media_type`      - Media type, also see `media_types`.
- **upload_drive** - You can upload file to cloud drive.
  - `enable_upload_file` - Enable upload file, default `false`.
  - `remote_dir` - Where you upload, like `drive_id/drive_name`.
  - `upload_adapter` - Upload file adapter, which can be `rclone`, `aligo` (separate optional dependency). If it is `rclone`, it supports all `rclone` servers that support uploading. If it is `aligo`, it supports uploading `Ali cloud disk`.
  - `rclone_path` - RClone exe path, see [How to use rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone)
  - `before_upload_file_zip` - Zip file before upload, default `false`.
  - `after_upload_file_delete` - Delete file after upload success, default `false`.
- **file_name_prefix** - Custom file name, use the same as **file_path_prefix**
  - `message_id` - Message id
  - `file_name` - File name (may be empty)
  - `caption` - The title of the message (may be empty)
- **file_name_prefix_split** - Custom file name prefix symbol, the default is `-`
- **Concurrency** is automatic. Legacy `max_download_task` and `max_concurrent_transmissions` are optional positive upper bounds. The default `priority` scheduler admits up to four files, `single` admits one. The connection cap is eight. Actual concurrency varies with the workload and network.
- **hide_file_name** - Whether to hide the web interface file name, default `false`
- **web_host** - Web host
- **web_port** - Web port
- **language** - Application language, the default is English (`EN`), optional `ZH`(Chinese),`RU`,`UA`
- **web_login_secret** is required when Web is enabled. Choose a private, non-empty string.
- **log_level** - see `logging._nameToLevel`.
- **forward_limit** - Limit the number of forwards per minute, the default is 33, please do not modify this parameter by default.
- **allowed_user_ids** - Who is allowed to use the robot? The default login account can be used. Please add single quotes to the name with @.
- **date_format** Support custom configuration of media_datetime format in file_path_prefix.see [python-datetime](https://docs.python.org/3/library/datetime.html)
- **enable_download_txt** Enable download txt file, default `false`

<details>
<summary>Screenshots</summary>

React sources live in [frontend](frontend). Run `npm ci --ignore-scripts` and `npm run build` there after edits. Set `Q_BROWSER` to Chrome and `PYTHON` to a Python with the app dependencies. Use `npm test` for isolated browser tests.

![Bot](./screenshot/bot.gif)

</details>

## Contributing

### Contributing Guidelines

Read through our [contributing guidelines](https://github.com/tangyoha/telegram_media_downloader/blob/master/CONTRIBUTING.md) to learn about our submission process, coding rules and more.

### Want to Help?

Want to file a bug, contribute some code, or improve documentation? Excellent! Read up on our guidelines for [contributing](https://github.com/tangyoha/telegram_media_downloader/blob/master/CONTRIBUTING.md).

### Code of Conduct

Help us keep Telegram Media Downloader open and inclusive. Please read and follow our [Code of Conduct](https://github.com/tangyoha/telegram_media_downloader/blob/master/CODE_OF_CONDUCT.md).


### Sponsor

[PayPal](https://paypal.me/tangyoha?country.x=C2&locale.x=zh_XC)


## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=tangyoha/telegram_media_downloader&type=Date)](https://star-history.com/#tangyoha/telegram_media_downloader&Date)
