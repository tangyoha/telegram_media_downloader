# Docker setup and upgrades · 3.0.0

[中文](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker) · [Rclone uploads](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) · [Release notes](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.0)

This guide uses the **3.0.0** release image and its matching Compose file. If you already have a profile or downloads, read [Backups and upgrades](#backups-and-upgrades) first.

## 1. Check the host

- On Linux x86_64 or arm64, install [Docker Engine](https://docs.docker.com/engine/install/) and the [Compose v2 plugin](https://docs.docker.com/compose/install/linux/). Check that `docker compose version` works.
- For Docker Desktop, use Linux containers and **version 4.34 or later**. Sign in to Desktop, open **Settings → Resources → Network**, check **Enable host networking**, apply the change and restart. Host networking is incompatible with Enhanced Container Isolation. See [Docker's setup instructions](https://docs.docker.com/engine/network/drivers/host/#docker-desktop).
- The release uses `network_mode: host`. Use the host port directly and leave out `ports:` and `-p`. Older bridge setups with port forwarding may return `403 invalid_origin`. **The bridge fix is not part of 3.0.0.**

## 2. Prepare a new installation

Run this block once, from the parent directory, in a Linux, macOS or WSL shell. It stops before downloading anything if the directory exists.

```sh
mkdir -m 700 tmd-300 && (
  set -eu
  cd tmd-300
  umask 077
  base=https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0
  curl -fsSL "$base/docker-compose.yaml" -o docker-compose.yaml
  curl -fsSL "$base/examples/config.example.yaml" -o config.yaml
  curl -fsSL "$base/examples/data.example.yaml" -o data.yaml
  mkdir downloads log temp
)
```

You can also save the [Compose file](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/docker-compose.yaml), [configuration template](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/config.example.yaml) and [retry template](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/data.example.yaml) manually, using the three output names above. After all three downloads succeed, run `cd tmd-300`. Run every Compose command below from this directory.

### Choose how to sign in

**Browser**. Edit `config.yaml` to contain the following settings, keeping only one `chat` entry. Replace the placeholder with a unique random password of at least 12 characters. Keep it separate from your Telegram two-step verification password. This example limits access to the local host.

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
web_host: 127.0.0.1
```

**Terminal**. Leave the web app disabled, add your own [`api_id` and `api_hash`](https://my.telegram.org/apps) and replace the empty `chat` list with [a batch rule](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#batch-downloads). The interactive sign-in command is in step 3.

### Choose the right proxy

| Connection | Where to configure it | What to enter |
| --- | --- | --- |
| Pulling the image | Docker Desktop or the Docker daemon | The proxy your network requires to reach Docker Hub |
| Telegram sign-in, downloads, reconnections and Bot | The sign-in page or `proxy` in `config.yaml` | The default is a direct connection. In host mode, a proxy on the Docker host may be reachable at `127.0.0.1:7897` |
| Telegram proxy on another computer | Same as above | Use that computer's LAN address and listening port. Limit incoming access to trusted clients |
| Rclone cloud uploads | [Container environment](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) | Set `HTTPS_PROXY` if needed. Rclone does not inherit Telegram's proxy setting |
| Browser access | `web_host`, `web_port` or an [HTTPS reverse proxy](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#remote-access) | This controls inbound access to the management page |

Optional example for `config.yaml`. Use the port your proxy actually listens on. On a NAS, `127.0.0.1` refers to the NAS itself.

```yaml
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 7897
```

Supported schemes are `socks5`, `socks4` and `http` (CONNECT). Supply `username` and `password` if required. SOCKS4 accepts only a user ID. Older installations may still have `py_proxy`. Remove both settings to switch to a direct connection.

### Why older bridge deployments can return 403

When Docker maps `127.0.0.1:15000` to container port `5000`, the service may see a gateway IP while the browser still sends the host address and port. Version 3.0.0 expects loopback requests for local browser addresses, and the browser port must match the listener. Either mismatch can block the UI before Telegram sign-in.

Use the host configuration above for 3.0.0. If port 5000 is busy, set `web_port: 15000` and open `http://127.0.0.1:15000/`. Keep the admin password, origin and CSRF checks. Review the proxy address before switching network modes.

In a bridge container, `127.0.0.1` refers to that container. For an outbound Telegram proxy on the [Docker Desktop host](https://docs.docker.com/desktop/features/networking/networking-how-tos/#i-want-to-connect-from-a-container-to-a-service-on-the-host), use `host.docker.internal` and the actual proxy port. On native Linux you can set `extra_hosts: ["host.docker.internal:host-gateway"]` and allow only trusted clients to reach the proxy’s listening interface.

## 3. Pull and check the image

Continue only if each command succeeds. The Compose file pins `tangyoha/telegram_media_downloader:3.0.0`.

```sh
docker compose config --quiet
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
```

The first command checks the Compose file. The last checks the bundled templates, web assets, Rust worker, IPC and encrypted storage in a temporary directory. Look for `"ok": true` and `"network": false`. Startup and sign-in will test your own configuration and connectivity.

**Terminal sign-in only**. Before starting the service, run the following in an interactive terminal and follow the prompts. The one-off container stores authorization in the same project's volumes. Skip this command if using the browser.

```sh
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml
```

## 4. Start and verify

```sh
docker compose up -d --no-build --pull never
docker compose ps -a
docker compose logs --tail=60 telegram_media_downloader
```

With the web app enabled, open [http://127.0.0.1:5000/](http://127.0.0.1:5000/) on the host. Alternatively, `curl --noproxy '*' -fsS http://127.0.0.1:5000/api/health` should return `{"ok":true}`. This checks web access only.

1. Unlock the page with the management password. Enter your [API ID and API Hash](https://my.telegram.org/apps) in Settings. Configure a proxy if needed.
2. For QR sign-in, open Telegram on your phone and choose **Settings → Devices → Link Desktop Device**. For phone sign-in, include your country code and follow Telegram's instructions to obtain the code. Enter your two-step verification password if prompted.
3. Create a download task with a message link you have permission to access. Check the project's `downloads/` folder for the completed file. The container writes to `/app/downloads` by default.
4. Locking the page ends the browser session. The saved Telegram authorization survives a restart. With both Web and Bot disabled, batch mode exits after processing its queue. An empty `chat` list schedules no history downloads.

### Access from another device

- **Server or NAS**. Keep `web_host: 127.0.0.1`. On your computer run `ssh -N -L 5000:127.0.0.1:5000 user@server`, substituting your own SSH account and host. Leave the connection open and visit the local URL.
- **Trusted LAN**. When Web is enabled, omitting `web_host` binds to all IPv4 interfaces by default. Restrict the firewall to trusted clients and use the host's numeric private IPv4 address, for example `http://192.168.1.7:5000/`. HTTP carries passwords and session cookies in plain text.
- **HTTPS reverse proxy**. Follow the [remote access instructions](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#remote-access) to set one fixed `web_public_origin` and narrowly scoped `web_trusted_proxies`. Only configured proxies can access the management page in this mode. Keep the HTTP port off the public internet.

## Backups and upgrades

Stop the service with `docker compose stop`. Record the original directory, project name, custom mounts and image tag. Back up these files and volumes while the service is stopped.

| Mount | Contents |
| --- | --- |
| `config.yaml` and `data.yaml` | Settings, history cursors and retry lists. Both must be writable files |
| `state` → `/state` | Telegram user profile and recovery records for interrupted YAML writes |
| `keys` → `/keys` | Matching private encryption key. Protect both backups |
| `sessions` → `/app/sessions` | Bot session, delivery journal, listeners and web task state |
| `downloads/`, `temp/`, `log/` | Preserve downloads including hidden `.tdl-*` files. Keep temporary files and logs as needed |

Merge the [release Compose settings](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/docker-compose.yaml) into your existing setup. Keep the original project name and mounts. Update the pinned image tag when changing versions. Repeat the checks and startup commands, then verify the account, cursor and one small download. **Do not run `docker compose down -v`**. Run only one writer per configuration and profile.

- For a pre-v3 Pyrogram user session, back up and move aside `media_downloader.session` and its SQLite sidecars, retain the Bot session and sign in again. Change the old `telegram_schedule: legacy` to `priority` or `single`. See [upgrade notes](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#upgrades-and-recovery).
- The two default YAML mounts support interrupted-write recovery. For atomic replacement, put both files in `settings/`, replace the two single-file mounts with `./settings:/app/settings`, set `TMD_CONFIG_DIR=/app/settings` on the service and use `--config /app/settings/config.yaml` for terminal sign-in.
- If a shared filesystem supports neither exclusive rename nor hard links, stop and back up before migrating files and checkpoints to a named volume. Save the [optional override](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/docker-compose.media.yaml). From then on, start every command with `docker compose -f docker-compose.yaml -f docker-compose.media.yaml`. Existing files are not moved automatically.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Missing bind source or a directory where a file should be | Check both YAML files, their names and permissions next to the Compose file. Back up existing contents first |
| Browser cannot connect | Check Web is enabled, the placeholder password was replaced, the port is free and Desktop host networking is on. For a port conflict, change `web_port`, the browser URL and both ends of the tunnel together |
| HTTP 403 or `invalid_origin` | Use host networking with the same port throughout. Use `127.0.0.1` locally or a numeric private IPv4 on a LAN. Direct HTTP rejects forwarding headers. Keep your Telegram profile intact |
| Telegram sign-in or download timeout | Verify the container can reach the proxy host and port. Image pulls use a separate network path |
| Authorization missing after recreation | Stop and check the project name and mounts. Locate the original profile and matching key before attempting a fresh login |
| Download reaches 100% but retries | Check space, permissions, hidden checkpoints and filesystem support. If cloud uploads are enabled, verify the remote file and the upload result |

Redact credentials, QR codes, tokens, authorization files and private links from support requests. [Original Docker guide and revision history](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker/_history)
