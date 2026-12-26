# 用 rclone 上传网盘 · 3.0.2

[English](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) · [Docker 安装](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker) · [旧版教程](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘/_history)

## Docker

3.0.2 镜像已内置 rclone。请先按 Docker 教程启动一次。快速安装使用自动生成的 `./settings/config.yaml`，单文件挂载的用户沿用宿主机原来的 `config.yaml`。**先持久化 rclone 配置，再授权网盘**，否则退出一次性容器后可能丢失授权。

1. 在项目目录中执行 `docker compose stop` 停止现有服务。若没有现成的 rclone 配置，运行 `mkdir -m 700 rclone-config` 创建私有目录。在 `docker-compose.yaml` 中找到服务的现有 `volumes:` 列表，追加这一行，保留其他挂载。

   ```yaml
      - ./rclone-config:/root/.config/rclone
   ```

   若要沿用宿主机现有配置，可改为取消发布文件里 `- ${HOME}/.config/rclone:/root/.config/rclone` 前的注释。两种挂载选一种即可。确认宿主机来源目录正确，容器需要写权限来刷新授权。保护好目录中的令牌。

2. 在同一项目目录逐条执行以下命令。配置时将远端命名为 `drive`，或将后续示例中的 `drive` 换成自己的远端名。无浏览器的 NAS 或服务器可参考 [rclone 远程授权说明](https://rclone.org/remote_setup/)。

   ```sh
   docker compose config --quiet
   docker compose run --rm --no-deps telegram_media_downloader rclone config
   docker compose run --rm --no-deps telegram_media_downloader rclone listremotes
   docker compose run --rm --no-deps telegram_media_downloader rclone lsd drive: >/dev/null
   ```

   第二次启动的一次性容器应仍能列出 `drive:`。最后一条验证远端目录读取权限，不验证写入权限。已有授权时可跳过 `rclone config`。

3. 将下面的内容合并进项目的 `config.yaml`。若已有 `upload_drive`，在原节点内编辑。

   ```yaml
   upload_drive:
     enable_upload_file: true
     upload_adapter: rclone
     rclone_path: /usr/bin/rclone
     remote_dir: "drive:telegram"
     before_upload_file_zip: false
     after_upload_file_delete: false
   ```

4. 运行 `docker compose up -d --no-build --pull never`。下载一个你有权使用的小文件，在网盘的 `telegram` 目录及子目录中确认文件和大小。排查问题时保持 `after_upload_file_delete: false`。

## 网络和同名文件

- Telegram 的 `proxy` 不会自动传给 rclone。若网盘访问需要 HTTP 代理，可在服务下的 `environment` 中加入以下变量，和 `volumes` 同级。示例采用 Host 网络，替换成容器能访问的真实 HTTP 代理地址。参见 [rclone 代理设置](https://rclone.org/docs/#http-proxy-string)。

  ```yaml
  environment:
    HTTPS_PROXY: http://127.0.0.1:7890
    HTTP_PROXY: http://127.0.0.1:7890
    NO_PROXY: localhost,127.0.0.1
  ```

- 默认保留本地副本。上传遇到同名文件时，程序跳过覆盖并尝试核对内容。无法确认一致时会保留本地文件。核对网盘内容后再决定如何处理，勿直接删除进度或本地文件。
- rclone 跳过 SFTP、FTP、SMB、WebDAV 或 S3 兼容服务上的同名文件时，即使哈希一致，也可能指向同一份数据。此时若开启自动删除，程序会保留原件并报告上传失败。请核对实际路径，共享存储建议关闭自动删除。
- union 或 chunker 使用本地别名时，只有确认实际文件独立才会清理原件。默认分片即使索引只有 MD5，也会用 SHA-256 核对实际分片和原文件。使用自定义分片命名、起始编号或环境变量覆盖组合后端配置时，验证可能需要完整回读文件。此时即使内容一致也无法确认副本独立，建议关闭自动删除。
- 开启网盘上传时，Web 单条下载不会在重启后自动重放。`after_upload_telegram_delete` 单独控制上传到 Telegram 后的清理。

## 在宿主机直接运行

Windows、Linux、macOS 原生包和源码安装请先[安装 rclone](https://rclone.org/downloads/)，使用**运行下载器的同一系统账户**执行 `rclone config`、`rclone listremotes`，按需把 `rclone_path` 改为实际可执行文件路径，例如 `'D:\rclone\rclone.exe'`。宿主机不需要容器挂载。
