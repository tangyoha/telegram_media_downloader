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

Run a batch from `config.yaml` or send private commands and links to an optional Bot. Both entry points share one Rust user session over local IPC v2. Python manages filters, naming, progress, cloud uploads and the Web UI. Pyrogram handles the Bot. The [Rust engine](https://github.com/tangyoha/tmd-grammers) is pinned to `tmd-grammers==0.6.1`.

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

This example selects [MiniOS News message 354](https://t.me/minios_news/354). Both endpoints are inclusive. Set `end_message_id: 0` for an open-ended range. Replace 7897 with a reachable local SOCKS5 or mixed port. Use loopback without credentials. The worker does not use system proxy settings.

```yaml
telegram_backend: rust_ipc
telegram_schedule: priority
enable_web: false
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

Run `python media_downloader.py` in a terminal. The first login prompts for [API credentials](https://my.telegram.org/apps), your phone number, the code and any two-step password. Use `telegram_user_id` to pin an expected account. Run one instance per profile. Windows uses the current user's DPAPI. On Unix back up the private profile and its matching key, stored in `~/.telegram_media_downloader/default` by default.

- `chat_id` accepts a username, signed numeric ID or `me` for Saved Messages. Use `limit` to bound history and `download_filter` for [filters](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter). Keep the updated cursor and retry lists.
- For Bot mode set `bot_token`, `api_id` and `api_hash`. Use `chat: []` for Bot-only operation. Only the owner is allowed by default. The Bot has a separate session. On Python 3.15 it uses pure Python encryption.
- Web access is disabled by default. Set `enable_web: true` and a private `web_login_secret` to sign in as `root` at `http://127.0.0.1:5000`. Keep the interface on loopback.
- Remove `download_engine` when upgrading. The old Pyrogram user backend and `legacy` scheduler are retired. Choose `priority` (default) or `single`. Stop the app and back it up. Move aside `media_downloader.session` and its SQLite sidecars. Keep the Bot session, journal, progress and downloads.

### Upgrade and recovery

- `after_upload_telegram_delete` requires a YAML boolean. Use unquoted `false` to keep the local copy. The default remains `true`.
- Review existing filters containing dates in filenames. Older versions may have changed a saved expression irreversibly. Restoring operator access pauses rules that form a cycle and retains their cursors. Remove conflicting rules with `/stop` before restarting or registering again.
- Oversized copies and uploads fail explicitly. Review the original text, entities and suffix. After a title change only a verified, confirmed delivery can be reused. For a legacy record with a conflicting path, verify the receipt and restore the original path. Keep the journal to avoid duplicate sends.
- Keep hidden `.tdl-*` files with downloads. Older files without an ownership receipt remain on disk after upload. A direct Bot attachment with an existing file of the same size is downloaded into private staging for comparison. Identical bytes are skipped and a content conflict leaves the existing file untouched.

## Docker

On Linux with Compose v2, prepare both YAML files and the matching manylinux wheel. Run the login step only for a new profile and adjust the proxy port.

```console
docker compose build --build-arg TMD_WHEEL_SOURCE=candidate
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml --proxy-port 7897
docker compose up -d --no-build --pull never
```

Compose uses host networking. The proxy must be reachable on loopback in the same network namespace. Docker Desktop requires host networking support or a proxy in a shared namespace. Authorization, keys and journals persist separately in `/state`, `/keys` and `/app/sessions`. Downloads, logs, temporary files and the YAML files are host mounts. Keep the volumes and back them up before upgrades. After the engine ships, default builds install the pinned release from PyPI.

Linux first tries an exclusive rename for downloads and checksums. If unavailable, it can publish via a hard link in the same directory. If neither is supported, stop the service, back up and migrate existing files and checkpoints, then use `docker compose -f docker-compose.yaml -f docker-compose.media.yaml` for every Compose command. The optional named volume does not import the old directory. If an interruption leaves multiple links, stop and verify the file identities and hashes before recovery.

## Additional options

- **media_types** - Type of media to download, you can update which type of media you want to download it can be one or any of the available types.
- **file_formats** - Supply a nonempty list for each enabled `audio`, `document` and `video` type. Set `[all]` explicitly to allow every format for that type.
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
- **max_download_task** - The maximum number of task download tasks, the default is 5.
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

![Web](./screenshot/web_ui.gif)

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
