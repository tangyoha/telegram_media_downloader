# Run the downloader with Docker

[Home](https://github.com/tangyoha/telegram_media_downloader/wiki/Home) · [中文](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker) · [Networking and proxies](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN)

**Already running the downloader? Read the [upgrade guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN)** and keep the original directory, project name, volumes and network mode. Use the quick start below only for new installations.

## New installation with the 3.0.2 image

Use Linux x86_64, arm64 or Docker Desktop running Linux containers. Check that `docker compose version` reports Compose v2.

Open a terminal in an **empty private directory**. Save the [3.0.2 quick start file](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.2/docker/quick.yaml) as `docker-compose.yaml` or use the first command below to download it. Continue only after each command succeeds.

```sh
curl -fL https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.2/docker/quick.yaml -o docker-compose.yaml
docker compose config --quiet
docker compose pull
docker compose up -d --no-build
docker compose logs --tail=60 telegram_media_downloader
```

This file pins `tangyoha/telegram_media_downloader:3.0.2` from [Docker Hub](https://hub.docker.com/r/tangyoha/telegram_media_downloader). To follow stable releases, use `image: tangyoha/telegram_media_downloader:latest`. Back up before running `pull` and `up` for each update. The file includes a `build:` section for source builds. Use `--no-build` when you have only this file.

On first start, the downloader creates `config.yaml` and `data.yaml` under `./settings/` in this directory. The startup logs tell you the address and where to find the password.

1. Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/) on the computer running Docker. For a remote server or NAS, set up an SSH tunnel using the [networking guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN).
2. Open `./settings/config.yaml` locally and find `web_login_secret`. Enter the **8-character random web password** inside the quotes. Keep this password separate from your Telegram two-step verification password.
3. Follow [Your first download](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download-EN) to enter your Telegram app credentials, sign in and save a small attachment. Look in `downloads/` under the project directory. The web console requires at least 8 characters when changing the web password. A longer, unique random password is recommended.

If host file permissions prevent you from reading the file, use **your own private terminal** to view this one setting while the container is running. The command displays the password on screen. Keep its output out of screen recordings, logs and support requests.

```sh
docker compose exec -T telegram_media_downloader grep '^web_login_secret:' /app/settings/config.yaml
```

### Where downloads appear on the host

The default bind mount is `./downloads:/app/downloads`. The left side is a host directory. The right side is the directory seen by the app.

| Web download folder | Container path | Host path with the default mount |
| --- | --- | --- |
| `./downloads` | `/app/downloads` | `./downloads` |
| `downloads/videos` | `/app/downloads/videos` | `./downloads/videos` |
| `videos` | `/app/videos` | Outside the mount. Files may disappear when you recreate the container |

To store downloads on a NAS, change only the host side, for example `/volume1/Telegram:/app/downloads`. Keep the Web folder at `./downloads` or leave `save_path: /app/downloads` in YAML. Stop the service and copy existing files, including hidden checkpoints, before changing the mount. Check the resolved paths with `docker compose config` in a private terminal. This command may show secrets from your environment.

### If port 5000 is in use

Create or edit `.env` in the project directory. Set this one line and preserve everything else.

```dotenv
TMD_WEB_PORT=15000
```

Run the same `docker compose up -d --no-build` command again and open [http://127.0.0.1:15000/](http://127.0.0.1:15000/). Keep the generated container settings `web_host: 0.0.0.0` and `web_port: 5000`. The host publishes only on loopback. Docker Desktop needs no host networking for this setup. Keep the published port local.

### Manage the service

```sh
docker compose ps -a
docker compose stop
docker compose start
```

Choose one line to check status, stop or start again. The configuration generated under `settings/` is reused after a restart. Versions up to 3.0.2 also keep progress there. Later versions keep it in `user-v2.db` on the `sessions` volume. If the downloader finds existing data without its configuration, restore the original configuration before proceeding.

## Optional local build from source

Run these commands in the full source tree containing `Dockerfile` and `docker/quick.yaml`. The local build reuses the image tag, so pull again before switching back to the published image. Keep `--project-directory . -f docker/quick.yaml` on every command to reuse the same project name, volumes and host paths.

```sh
docker compose --project-directory . -f docker/quick.yaml up -d --build
docker compose --project-directory . -f docker/quick.yaml logs --tail=60 telegram_media_downloader
```

## Keep your existing installation intact

- **Stop the original Compose service and back up first.** Keep your directory, project name, original `-f` arguments, mounts and `TMD_CONFIG_DIR`. Avoid switching directories or creating a separate configuration to try the quick start. Do not run `docker compose down -v`, which deletes project volumes. Run a single instance that writes to this data.
- Back up both YAML files, the user profile and recovery records at `/state`, the matching key at `/keys`, bot sessions, task records and, after 3.0.2, progress at `/app/sessions`, and `downloads/` including hidden `.tdl-*` files. If a recreated container asks you to sign in again, check the original volume mounts first.
- **Upgrading from 3.0.0?** Keep the original `network_mode: host` and port settings. Change only `image:` to `tangyoha/telegram_media_downloader:3.0.2`. Run `docker compose pull` and `docker compose up -d --no-build` in the original project. For 2.x, follow the [migration guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) first.
- The 3.0.2 source files `docker-compose.yaml` (bridge) and `docker/host.yaml` (host) still use two individual file mounts. For standalone host networking, use `docker compose --project-directory . -f docker/host.yaml` from the project root. Preserve any existing custom directory mounts. Keep the records under `/state` if a single-file write was interrupted.
- If the download folder supports neither exclusive rename nor hard links, stop, back up and migrate files and checkpoints before switching to the matching volume override. In a source checkout, append `-f docker/media.yaml` after your original base file. For a standalone file, see the [recovery guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery-EN). Keep the same combination on every command. Existing files do not move to the named volume automatically.

<details>
<summary>Legacy v3.0.0 manual setup and host networking</summary>

`tangyoha/telegram_media_downloader:3.0.0` uses host networking. It predates automatic setup and bridge port support. For Docker Desktop, use 4.34 or later, sign in and turn on **Settings → Resources → Network → Enable host networking**, then apply and restart. This feature is incompatible with Enhanced Container Isolation. See [Docker host networking](https://docs.docker.com/engine/network/drivers/host/#docker-desktop).

### 1. Save three files in a new private directory

| Download from v3.0.0 | Local file name |
| --- | --- |
| [Compose file](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/docker-compose.yaml) | `docker-compose.yaml` |
| [Configuration template](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/config.example.yaml) | `config.yaml` |
| [Progress template](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/data.example.yaml) | `data.yaml` |

Check that both application YAML files are writable regular files. Edit `config.yaml` in place, keeping only one `chat` entry. Replace the placeholder with a unique random web password of **at least 12 characters**. The v3.0.0 web console also requires 12 or more characters when changing the password.

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
web_host: 127.0.0.1
```

This example limits access to the local machine. Host networking uses the application port directly. Omit `ports:` and `-p`. To change the port, add `web_port: 15000` here and also use 15000 in your browser.

### 2. Check and start the service

Run these commands in the directory with the three files. Continue only after each command succeeds.

```sh
docker compose config --quiet
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
```

The runtime check uses templates in a temporary directory. Look for `"ok": true` and `"network": false`. It checks the application and engine. Startup and sign-in test your configuration and Telegram connectivity. Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/), enter the password you chose and continue with [Your first download](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download-EN).

<details>
<summary>Terminal sign-in only for v3.0.0</summary>

Leave the web console disabled. Set your own `api_id`, `api_hash` and [batch tasks](https://github.com/tangyoha/telegram_media_downloader/wiki/Download-Guide-EN). After the checks pass and before `up`, run this command in an interactive terminal. Skip this step for browser sign-in.

```sh
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml
```

The same Compose project’s volumes retain authorization. With the web console and bot disabled, batch mode exits after processing the queue. An empty `chat: []` schedules no history downloads.

</details>

</details>

[Upgrade to 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0-EN) · [Recover downloads](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery-EN) · [Proxies, remote access and 403 errors](https://github.com/tangyoha/telegram_media_downloader/wiki/Network-EN)
