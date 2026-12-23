# 群晖 NAS 安装 Telegram Media Downloader · 3.0.0

> 原教程作者：[Odin](https://t.me/Odinluo) · [原教程截图及修订历史](https://github.com/tangyoha/telegram_media_downloader/wiki/使用群晖的docker安装-telegram_media_downloader/_history)

本页适用于支持 Linux x86_64 或 arm64 容器的 NAS。先确认机器能使用 Docker 和 Host 网络。**已有安装先停机备份，沿用原项目名和目录。** 新安装请选择一种方式，避免在图形界面和 SSH 中创建两套项目。

## 方式一：Container Manager 项目

1. 在 NAS 上准备一个仅管理员可读写的目录，例如 `/volume1/docker/tmd`。在其中建立 `downloads`、`log`、`temp`。下载[配置模板](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/config.example.yaml)和[进度模板](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/data.example.yaml)，分别保存为 `config.yaml`、`data.yaml`。这两个文件必须可以写入。
2. 按下文配置管理页。下载[发布版 Compose 文件](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/docker-compose.yaml)。只用发布镜像时，删去服务下从 `build:` 开始的四行源码构建配置，保留 `image: tangyoha/telegram_media_downloader:3.0.0`、`network_mode: host` 和全部卷。无需额外映射端口。
3. 在 Container Manager 的「项目」中创建项目，选择固定的项目名，工作路径指向刚才的目录。在编辑器中粘贴调整后的 Compose 内容。这里直接使用 Host 网络，不需要 Web Station 门户。参见[群晖项目说明](https://kb.synology.com/en-global/DSM/help/ContainerManager/docker_project)。
4. 完成后启动项目，在容器日志确认消息。若管理器不支持当前 Compose 语法，请在可用的 Compose v2 环境里使用下方终端方式，不要删掉会话、密钥或配置挂载来绕过错误。

## 方式二：SSH 与 Compose v2

通过受信任的 SSH 连接进入 NAS，使用有权操作容器的账户，运行 `docker compose version`。按 [Docker 教程](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker)准备同一个目录中的三份文件。已手动准备好文件时直接进入该目录，使用文件名 `docker-compose.yaml`。先按下文编辑 `config.yaml`，再逐条运行。

```sh
docker compose config --quiet
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
docker compose ps -a
docker compose logs --tail=60 telegram_media_downloader
```

`--check-runtime` 使用内置模板离线检查程序，并不验证 NAS 能否访问 Telegram。

## 访问与登录

**推荐 SSH 隧道**。编辑 `config.yaml`，保留一个 `chat: []`，把占位符换成至少 12 位的独立随机管理密码。

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
web_host: 127.0.0.1
web_port: 8050
```

群晖的管理服务可能已使用 5000 端口。示例选用 8050，若已占用请在应用配置、隧道两端和浏览器地址中一起更换。**在自己的电脑上**建立隧道，替换用户名和 NAS 地址。

```sh
ssh -N -L 8050:127.0.0.1:8050 user@nas
```

保持终端打开，访问 [http://127.0.0.1:8050/](http://127.0.0.1:8050/)。若选择直接从可信局域网访问，改用 `web_host: 0.0.0.0`，用防火墙限制来源，浏览器使用 NAS 的实际私有 IPv4，例如 `http://192.168.1.20:8050/`。HTTP 明文传输，勿直接开放到公网。

解锁管理页，在「设置」填入自己的 [API ID 和 API Hash](https://my.telegram.org/apps)。用手机 Telegram 扫描登录页二维码，或按提示用手机号登录。新建一条有访问权限的下载任务，确认文件出现在 NAS 项目目录下的 `downloads/`。

## 群晖上常见的问题

- **旧教程的 8050 映射到 5000 后出现 403**。在 3.0.0 使用 Host 网络，直接将应用的 `web_port` 设为 8050。用同一个端口访问。Bridge 兼容修复不在 3.0.0 中。
- **电脑能访问 Telegram，NAS 登录却超时**。Host 模式下的 `127.0.0.1` 是 NAS 本机。若代理在电脑上，要填电脑的局域网地址和实际代理端口，并只允许受信任的设备连接。参见[代理对照](https://github.com/tangyoha/telegram_media_downloader/wiki/Network#telegram-代理应该填什么)。
- **下载文件找不到**。默认 `./downloads:/app/downloads` 左边是项目目录中的子目录。改存其他共享文件夹时，仅把左边换成 NAS 的实际目录并确认写权限，保留右边的容器路径。旧文件和隐藏的 `.tdl-*` 断点需停机迁移。
- **更新后要求重新登录**。先停机核对项目名和卷，原来的 `/state`、`/keys`、`/app/sessions` 要一起保留。升级前备份原项目、两个 YAML、卷和下载目录。避免执行项目清理或删除卷。详见[升级与备份](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0#先做一份能还原的备份)。
