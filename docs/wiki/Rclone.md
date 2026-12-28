# Rclone cloud uploads · 3.0.2

[中文](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘) · [Docker setup](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English) · [Previous guide](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone/_history)

## Docker

The release image includes rclone. Follow the Docker guide for the first launch. Quick setup creates `./settings/config.yaml`. With individual file mounts, edit the original `config.yaml` on the host. **Mount the rclone configuration directory before authorizing cloud access** so that credentials survive one-off containers.

1. In the project directory, stop any running instance with `docker compose stop`. For a fresh setup, create a private directory with `mkdir -m 700 rclone-config`. Append this entry to the service's existing `volumes:` list in `docker-compose.yaml`. Keep all other mounts.

   ```yaml
      - ./rclone-config:/root/.config/rclone
   ```

   To reuse an existing host configuration, uncomment `- ${HOME}/.config/rclone:/root/.config/rclone` in the release file instead. Choose only one mount. Check which host user owns the source directory and allow the container to write refreshed tokens. Keep that directory private.

2. Run the following from the same directory. Name the remote `drive` or replace the name everywhere below. For a headless server, see [rclone's remote authorization guide](https://rclone.org/remote_setup/).

   ```sh
   docker compose config --quiet
   docker compose run --rm --no-deps telegram_media_downloader rclone config
   docker compose run --rm --no-deps telegram_media_downloader rclone listremotes
   docker compose run --rm --no-deps telegram_media_downloader rclone lsd drive: >/dev/null
   ```

   A second container should still list `drive:`. The last command checks permission to list remote directories. Use a test download to check writes. Skip `rclone config` if already authorized.

3. Merge these values into `config.yaml`. Edit the existing `upload_drive` section if present.

   ```yaml
   upload_drive:
     enable_upload_file: true
     upload_adapter: rclone
     rclone_path: /usr/bin/rclone
     remote_dir: "drive:telegram"
     before_upload_file_zip: false
     after_upload_file_delete: false
   ```

4. Run `docker compose up -d --no-build --pull never`. Download a small file you have permission to use. Check the file and its size under the remote `telegram` directory, including subfolders. Keep `after_upload_file_delete: false` while testing.

## Proxy and file conflicts

- Rclone does not inherit the Telegram `proxy` setting. If cloud access requires an HTTP proxy, add the following environment variables under the service, alongside `volumes`. Replace the example host-mode address with an HTTP proxy reachable from the container. See [rclone proxy settings](https://rclone.org/docs/#http-proxy-string).

  ```yaml
  environment:
    HTTPS_PROXY: http://127.0.0.1:7890
    HTTP_PROXY: http://127.0.0.1:7890
    NO_PROXY: localhost,127.0.0.1
  ```

- The default keeps local copies. A remote file with the same name will not be overwritten. If the application cannot confirm a match, it retains the local file. Check both copies before retrying.
- When rclone skips an existing SFTP, FTP, SMB, WebDAV or S3-compatible destination, a matching hash alone cannot prove the files are independent. If automatic deletion is enabled, the app keeps the source and reports the upload as unsuccessful. Check the destination and keep automatic deletion off for shared storage.
- Local aliases used by union or chunker must resolve to separate files for automatic cleanup. For the default split layout, the app checks the actual parts against the source with SHA-256, including when the index contains only MD5. With custom chunk names, numbering or environment overrides for a wrapper, verification may read back the entire file. Keep automatic deletion off for these layouts because matching contents alone cannot establish that the copy is independent.
- With cloud uploads enabled, individual web downloads do not replay automatically after restart. Telegram uploads always keep local files. Cloud drive cleanup settings apply independently.

## Native installation

For Windows, Linux, macOS or source installations, [install rclone](https://rclone.org/downloads/), run `rclone config` and `rclone listremotes` as the user running the downloader and set `rclone_path` to the actual executable, for example `'D:\rclone\rclone.exe'` on Windows. Native installations do not need a container mount.

[Google Drive video from the original guide](https://www.youtube.com/watch?v=Sp9lG_BYlSg) · Credit to the original video creator. The screens may differ from the current release.
