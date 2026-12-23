# 群晖 NAS 安装 Telegram Media Downloader · 3.0.1

> 原教程作者：[Odin](https://t.me/Odinluo) · [原教程截图及修订历史](https://github.com/tangyoha/telegram_media_downloader/wiki/使用群晖的docker安装-telegram_media_downloader/_history)

本页适用于支持 Linux x86_64 或 arm64 容器的 NAS。**已有安装先按[升级指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0)停机备份，沿用原目录、项目名、卷和网络模式。** 新安装从下面两种方式中任选一种，避免在图形界面和 SSH 中创建两套项目。

在 NAS 上准备一个空的私有目录，例如 `/volume1/docker/tmd`。群晖的管理服务可能已占用 5000 端口，下面使用宿主机端口 8050，容器内部保留 5000。快速启动文件固定拉取 [Docker Hub](https://hub.docker.com/r/tangyoha/telegram_media_downloader) 的 `tangyoha/telegram_media_downloader:3.0.1`。希望跟随稳定版时可改用 `image: tangyoha/telegram_media_downloader:latest`，每次升级前先备份再拉取。

## 方式一 · Container Manager 项目

1. 在项目目录中建立可写的 `settings`、`downloads`、`log` 和 `temp` 子目录。首次启动会自动生成配置和进度文件。
2. 将 [3.0.1 快速启动文件](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.1/docker/quick.yaml)下载到该目录，另存为 `docker-compose.yaml`。只用发布镜像时可以移除 `build:` 及其缩进的子项。保留 `image:`、`ports:`、`environment:` 和所有卷。
3. 将 `ports` 和 `TMD_WEB_PUBLISHED_PORT` 中的两处 `${TMD_WEB_PORT:-5000}` 一起改成 `${TMD_WEB_PORT:-8050}`，保留 `TMD_WEB_INTERNAL_PORT` 的默认值。
4. 在 Container Manager 的「项目」中创建项目，选择固定项目名，工作路径指向刚才的目录，导入调整后的 Compose 文件。启动项目并查看日志。无需 Web Station 门户。参见[群晖项目说明](https://kb.synology.com/en-global/DSM/help/ContainerManager/docker_project)。

## 方式二 · SSH 与 Compose v2

通过 SSH 进入 NAS，使用有权操作容器的账户运行 `docker compose version`。在刚才准备的空目录里逐条运行。若目录已有 `.env`，跳过第二行并手动编辑其中的 `TMD_WEB_PORT`，保留其他设置。

```sh
curl -fL https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.1/docker/quick.yaml -o docker-compose.yaml
printf '%s\n' 'TMD_WEB_PORT=8050' >> .env
docker compose config --quiet
docker compose pull
docker compose up -d --no-build
docker compose ps -a
docker compose logs --tail=60 telegram_media_downloader
```

## 访问与登录

**在自己的电脑上**建立 SSH 隧道，替换用户名和 NAS 地址。若 8050 已被占用，请同时调整宿主机发布端口、隧道两端和浏览器地址。

```sh
ssh -N -L 127.0.0.1:8050:127.0.0.1:8050 user@nas
```

保持终端打开，访问 [http://127.0.0.1:8050/](http://127.0.0.1:8050/)。在 NAS 项目目录的 `settings/config.yaml` 中找到 `web_login_secret`，用引号里的 8 位随机密码解锁管理页。读取权限受限时参见 [Docker 教程](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker)。请勿分享密码、验证码或配置截图。

解锁管理页，在「设置」填入自己的 [API ID 和 API Hash](https://my.telegram.org/apps)。用手机 Telegram 扫描登录页二维码，或按提示用手机号登录。新建一条有访问权限的下载任务，确认文件出现在 NAS 项目目录下的 `downloads/`。

## 群晖上常见的问题

- **打开页面出现 403**。3.0.1 的 Bridge 模式只向本机发布端口。核对浏览器、隧道两端、宿主机发布端口和 `TMD_WEB_PUBLISHED_PORT` 都是 8050。已有 3.0.0 Host 部署沿用原 `web_port`，无须另加端口映射。需要局域网直连时参见[网络指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Network)。
- **电脑能访问 Telegram，NAS 登录却超时**。Bridge 模式下 `127.0.0.1` 指向下载器容器。若代理在电脑上，填电脑的局域网地址和实际代理端口，并只允许受信任的设备连接。参见[代理对照](https://github.com/tangyoha/telegram_media_downloader/wiki/Network#telegram-代理应该填什么)。
- **下载文件找不到**。默认 `./downloads:/app/downloads` 左边是项目目录中的子目录。改存其他共享文件夹时，仅把左边换成 NAS 的实际目录并确认写权限，保留右边的容器路径。旧文件和隐藏的 `.tdl-*` 断点需停机迁移。
- **更新后要求重新登录**。先停机核对项目名和卷，原来的 `/state`、`/keys`、`/app/sessions` 要一起保留。升级前备份原项目、两个 YAML、卷和下载目录。避免执行项目清理或删除卷。详见[升级与备份](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0#先做一份能还原的备份)。
