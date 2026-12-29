# 用 Docker 运行下载器

[首页](https://github.com/tangyoha/telegram_media_downloader/wiki/Home) · [English](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English) · [网络与代理](https://github.com/tangyoha/telegram_media_downloader/wiki/Network)

**已有安装请先看[升级指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0)**。沿用原目录、项目名、卷和网络模式。下方快速启动仅用于新安装。

## 新安装 · 直接拉取 3.0.2 镜像

使用 Linux x86_64、arm64 或运行 Linux 容器的 Docker Desktop。用 `docker compose version` 确认 Compose v2 可用。

在一个**空的私有目录**中打开终端，把 [3.0.2 快速启动文件](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.2/docker/quick.yaml)另存为 `docker-compose.yaml`。也可以用下面第一行下载。逐条执行，前一条成功后再继续。

```sh
curl -fL https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.2/docker/quick.yaml -o docker-compose.yaml
docker compose config --quiet
docker compose pull
docker compose up -d --no-build
docker compose logs --tail=60 telegram_media_downloader
```

该文件固定使用 [Docker Hub](https://hub.docker.com/r/tangyoha/telegram_media_downloader) 的 `tangyoha/telegram_media_downloader:3.0.2`。若希望跟随稳定版，可改用 `image: tangyoha/telegram_media_downloader:latest`，以后更新时先备份再执行 `pull` 和 `up`。文件中保留了供源码构建的 `build:`，仅下载这个文件时请使用 `--no-build`。

首次启动会自动在当前目录的 `./settings/` 中生成 `config.yaml` 和 `data.yaml`。日志只提示访问地址和密码位置。

1. 在运行 Docker 的电脑上打开 [http://127.0.0.1:5000/](http://127.0.0.1:5000/)。服务器或 NAS 上运行时，先按[网络指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Network)建立 SSH 隧道。
2. 在本机打开 `./settings/config.yaml`，找到 `web_login_secret`。输入引号内的 **8 位随机管理密码**。它只用来解锁网页，请与 Telegram 两步验证密码分开。
3. 按[第一次下载](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download)设置 Telegram 应用凭据、登录并下载一条小附件。默认在项目目录的 `downloads/` 中查看文件。Web 更改密码时至少需要 8 个字符，建议使用更长的独立随机密码。

若宿主机文件权限受限，可在容器运行时**仅在自己的私密终端**查看这一项。命令会在屏幕上显示密码，请勿录屏、转存日志或粘贴到问题反馈中。

```sh
docker compose exec -T telegram_media_downloader grep '^web_login_secret:' /app/settings/config.yaml
```

### 在宿主机上找到下载文件

默认挂载为 `./downloads:/app/downloads`。冒号左边是宿主机目录，右边是程序在容器里看到的目录。

| 网页填写的下载保存目录 | 容器路径 | 默认挂载下的宿主机位置 |
| --- | --- | --- |
| `./downloads` | `/app/downloads` | `./downloads` |
| `downloads/videos` | `/app/downloads/videos` | `./downloads/videos` |
| `videos` | `/app/videos` | 在挂载范围外，重建容器后可能丢失 |

要把文件放到 NAS，只改挂载左边，例如 `/volume1/Telegram:/app/downloads`。网页保留 `./downloads`，已有 YAML 可以沿用 `save_path: /app/downloads`。变更挂载前先停机，复制旧目录中的文件和隐藏断点。可在私密终端运行 `docker compose config` 核对实际路径，输出可能包含环境变量中的敏感信息。

### 5000 端口被占用

在项目目录新建或编辑 `.env`，只添加或修改下面这一行，保留其余设置。

```dotenv
TMD_WEB_PORT=15000
```

重新执行上面的 `docker compose up -d --no-build` 命令，打开 [http://127.0.0.1:15000/](http://127.0.0.1:15000/)。保留容器内生成的 `web_host: 0.0.0.0` 和 `web_port: 5000`。宿主机只向回环地址发布端口，无需开启 Docker Desktop 的 Host 网络。不要把端口映射改为对外开放。

### 日常管理

```sh
docker compose ps -a
docker compose stop
docker compose start
```

三条命令分别用于查看状态、停止和再次启动，按需选一条。首次生成的配置在 `settings/`。3.0.2 及更早版本的进度也在这里，之后的版本保存在 `sessions` 卷的 `user-v2.db`。重启会继续使用这些文件。遇到已有数据却缺少配置的提示时，请先找回原配置。

## 可选 · 从完整源码构建

在含 `Dockerfile` 和 `docker/quick.yaml` 的完整源码根目录构建。构建会使用同名本地镜像标签，切回发布镜像时请先重新拉取。以后每条命令都带上 `--project-directory . -f docker/quick.yaml`，以便复用同一项目名、数据卷和宿主机路径。

```sh
docker compose --project-directory . -f docker/quick.yaml up -d --build
docker compose --project-directory . -f docker/quick.yaml logs --tail=60 telegram_media_downloader
```

## 已有安装 · 保留原来的数据

- **先用原 Compose 命令停机并备份**。保留目录、项目名、原有 `-f` 参数、挂载和 `TMD_CONFIG_DIR`。不要为了使用快速启动而换目录或另建一份配置。不要执行 `docker compose down -v`，它会删除项目卷。只运行一个写入这些数据的实例。
- 同时保留配置和进度、`/state` 的用户授权与恢复记录、`/keys` 中配对的密钥、`/app/sessions` 中的 Bot 会话、任务记录和 3.0.2 之后版本的进度，以及 `downloads/` 和隐藏的 `.tdl-*` 文件。重建后若要求重新登录，先检查原卷是否仍挂在对应位置。
- **从 3.0.0 升级**时，保留原 Compose 的 `network_mode: host` 和端口设置，仅将 `image:` 更新为 `tangyoha/telegram_media_downloader:3.0.2`。在原项目中执行 `docker compose pull` 和 `docker compose up -d --no-build`。2.x 用户先按[升级指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0)迁移。
- 3.0.2 源码中的 `docker-compose.yaml`（Bridge）和 `docker/host.yaml`（Host）仍使用已有的两个单文件挂载，独立的 Host 方案在项目根目录使用 `docker compose --project-directory . -f docker/host.yaml`。已有目录挂载的用户请保留原来的自定义配置。单文件写入中断后请保留 `/state` 内的恢复记录。
- 如果下载目录既不支持禁止覆盖的原子改名，也不支持硬链接，先停机、备份并迁移已有文件及断点，再考虑对应的命名卷配置。完整源码在原基础文件后追加 `-f docker/media.yaml`。单文件安装见[恢复指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery)，此后每条命令都要使用相同组合。旧文件不会自动迁移到命名卷。

<details>
<summary>旧版参考 · v3.0.0 手动配置与 Host 网络</summary>

`tangyoha/telegram_media_downloader:3.0.0` 使用 Host 网络，没有上面的自动初始化和 Bridge 端口适配。使用 Docker Desktop 时，需 4.34 或更高版本，登录后在 **Settings → Resources → Network** 开启 **Enable host networking** 并应用重启。该功能与 Enhanced Container Isolation 不兼容。参阅 [Docker Host 网络说明](https://docs.docker.com/engine/network/drivers/host/#docker-desktop)。

### 1. 在新的私有目录里保存三个文件

| 从 v3.0.0 下载 | 本地文件名 |
| --- | --- |
| [Compose 文件](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/docker-compose.yaml) | `docker-compose.yaml` |
| [配置模板](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/config.example.yaml) | `config.yaml` |
| [进度模板](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/data.example.yaml) | `data.yaml` |

确认两个 YAML 配置文件是可写的普通文件。编辑 `config.yaml`，更新已有同名项，只保留一份 `chat`。把占位符换成至少 **12 个字符**的独立随机管理密码。v3.0.0 在 Web 更改密码时也要求至少 12 个字符。

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
web_host: 127.0.0.1
```

这个示例仅在本机访问。Host 网络直接使用应用端口，省略 `ports:` 与 `-p`。如需换端口，在此配置添加 `web_port: 15000`，浏览器也改用 15000。

### 2. 检查并启动

在这三个文件所在目录依次运行，前一条成功再继续。

```sh
docker compose config --quiet
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
```

运行时检查使用临时目录内的模板，预期有 `"ok": true` 和 `"network": false`。它检查程序和引擎，实际配置及 Telegram 连通性在启动、登录时验证。打开 [http://127.0.0.1:5000/](http://127.0.0.1:5000/)，输入刚才设置的密码，继续[第一次下载](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download)。

<details>
<summary>v3.0.0 仅使用终端登录</summary>

保留 Web 关闭，在配置中填入自己的 `api_id`、`api_hash` 和[批量任务](https://github.com/tangyoha/telegram_media_downloader/wiki/Download-Guide)。在上面的检查通过后、`up` 之前，用交互式终端执行以下命令。已用浏览器登录可跳过。

```sh
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml
```

同一 Compose 项目的卷会保留授权。关闭 Web 和 Bot 后，批量任务处理完会正常退出。`chat: []` 表示没有自动历史任务。

</details>

</details>

[升级到 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0) · [下载恢复](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery) · [代理、远程访问和 403](https://github.com/tangyoha/telegram_media_downloader/wiki/Network)
