# Docker 安装与升级 · 3.0.0

[English](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English) · [群晖 NAS](https://github.com/tangyoha/telegram_media_downloader/wiki/使用群晖的docker安装-telegram_media_downloader) · [网盘上传](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘) · [配置问题](https://github.com/tangyoha/telegram_media_downloader/wiki/config.yaml配置问题)

本文使用[正式版 3.0.0](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.0) 的镜像与 Compose 文件。已有任务或登录记录，请先看[升级与备份](#升级与备份)。新安装按下面的步骤走，先在浏览器中下载一个小文件，确认保存位置。

## 1. 确认环境

- Linux x86_64 或 arm64，安装 [Docker Engine](https://docs.docker.com/engine/install/) 和 [Compose v2 插件](https://docs.docker.com/compose/install/linux/)。运行 `docker compose version` 确认命令可用。
- 使用 Docker Desktop 时，选择 Linux 容器，版本须为 **4.34 或更高**。登录 Desktop，进入 **Settings → Resources → Network**，勾选 **Enable host networking**，应用并重启。该功能与 Enhanced Container Isolation 不兼容。见 [Docker 官方说明](https://docs.docker.com/engine/network/drivers/host/#docker-desktop)。
- 发布版使用 `network_mode: host`，直接使用宿主机端口，无需添加 `ports:` 或 `-p`。旧版 Bridge 端口映射可能返回 `403 invalid_origin`。**3.0.0 不含针对该问题的修复。**

## 2. 准备文件

下面的命令适用于 Linux、macOS 或 WSL 的 Shell。在要存放项目的目录运行。只在首次安装时执行，已有同名目录时会停止创建。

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

也可以手动下载 [docker-compose.yaml](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/docker-compose.yaml)、[配置模板](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/config.example.yaml)和[进度模板](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/examples/data.example.yaml)。按上面三个目标文件名保存在同一目录。确认下载成功后运行 `cd tmd-300`，后续 Compose 命令均在这里执行。

### 选择一种登录方式

**浏览器登录**。编辑 `config.yaml`，保留一个 `chat: []`，按下面的示例启用 Web。将占位符换成至少 12 位的独立随机管理密码，不要使用 Telegram 两步验证密码。示例显式限制为本机访问。

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
web_host: 127.0.0.1
```

**终端登录**。保留 Web 关闭，在配置中填写自己的 [`api_id` 和 `api_hash`](https://my.telegram.org/apps)，按[批量下载示例](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#批量下载)替换空的 `chat` 列表。终端登录命令在第 3 步。

### 代理填在哪里

| 需要连接的服务 | 配置位置 | 地址示例 |
| --- | --- | --- |
| Docker Hub 拉取镜像 | Docker Desktop 或 Docker 守护进程 | 仅在拉取失败且网络需要代理时配置 |
| Telegram 登录、下载、重连、Bot | 登录页或 `config.yaml` 的 `proxy` | 默认直连。Host 模式可填宿主机上实际可达的 `127.0.0.1:7897` |
| Telegram 代理运行在另一台电脑 | 同上 | 使用那台电脑的局域网 IP 和代理监听端口，限制允许接入的来源 |
| rclone 访问网盘 | [容器环境变量](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘) | 可单独设置 `HTTPS_PROXY`，不会自动采用 Telegram 的代理 |
| 浏览器访问管理页 | `web_host`、`web_port` 或 [HTTPS 反向代理](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#远程访问) | 这是入站访问，与 Telegram 代理分开 |

以下示例只在需要时加入 `config.yaml`。在 NAS 上，`127.0.0.1` 指向 NAS 本机。代理在笔记本上时，请使用笔记本的地址，并确认代理允许 NAS 访问。

```yaml
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 7897
```

支持 `socks5`、`socks4` 和 `http`（CONNECT）。按需设置 `username`、`password`，SOCKS4 只支持用户 ID。旧配置中的 `py_proxy` 仍会被读取，改为直连时一并移除代理设置。

### 旧 Bridge 部署为什么会出现 403

浏览器访问 `127.0.0.1:15000`，Docker 转发到容器的 `5000` 时，服务可能看到来自网关的请求，浏览器仍发送宿主机的地址和端口。3.0.0 的本机访问检查要求来源为回环，端口也要与应用监听端口一致。因此即使代理和 Telegram 都正常，管理页也可能在登录前拒绝访问。改成相同端口只解决其中一项。

3.0.0 按上文使用 Host 网络。若 5000 被占用，在配置中设 `web_port: 15000`，用 `http://127.0.0.1:15000/` 访问。保留管理密码、来源和 CSRF 校验。切换网络前先核对旧配置里的代理地址。

在 Bridge 下，`127.0.0.1` 指向容器自身。连接宿主机上的 Telegram 代理时，[Docker Desktop](https://docs.docker.com/desktop/features/networking/networking-how-tos/#i-want-to-connect-from-a-container-to-a-service-on-the-host) 可用 `host.docker.internal` 和实际代理端口。原生 Linux 可配置 `extra_hosts: ["host.docker.internal:host-gateway"]`，同时确认代理监听容器可达的接口并限制来源。这只涉及出站代理。

## 3. 拉取镜像并检查

每条命令成功后再执行下一条。镜像固定为 `tangyoha/telegram_media_downloader:3.0.0`，无需在本机构建。

```sh
docker compose config --quiet
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
```

第一条检查 Compose 文件。最后一条使用镜像内的模板，在临时目录检查 Web 资源、Rust 进程、IPC 和加密存储。结果应有 `"ok": true` 和 `"network": false`。实际的 `config.yaml` 和 Telegram 连通性要在启动时确认。

**仅终端登录时**，在交互式终端运行以下命令，按提示完成授权。浏览器登录跳过这一步。一次性容器退出后，授权保存在同一 Compose 项目的卷中。

```sh
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml
```

## 4. 启动并验证

```sh
docker compose up -d --no-build --pull never
docker compose ps -a
docker compose logs --tail=60 telegram_media_downloader
```

启用 Web 后，在下载器所在主机打开 [http://127.0.0.1:5000/](http://127.0.0.1:5000/)。也可用 `curl --noproxy '*' -fsS http://127.0.0.1:5000/api/health` 检查 Web 服务。返回 `{"ok":true}` 表示管理页可达，Telegram 授权还需在页面中确认。

1. 用管理密码解锁。在「设置」填入自己的 [API ID 和 API Hash](https://my.telegram.org/apps)，按需配置代理。
2. 扫码时在手机 Telegram 打开「设置 → 设备 → 连接桌面设备」。也可使用带国家代码的手机号，按 Telegram 的提示获取验证码。已开启两步验证时按提示输入密码。
3. 在「新建任务」粘贴一条你有权下载的消息链接。完成后检查项目下的 `downloads/`。默认保存路径是容器中的 `/app/downloads`。
4. 锁定管理页只会结束本次浏览器会话。下次启动会复用 Telegram 授权。无 Web、无 Bot 的批量模式在处理完队列后正常退出，`chat: []` 表示无自动历史任务。

### 从其他设备访问

- **服务器或 NAS**。建议保留 `web_host: 127.0.0.1`，在自己的电脑上运行 `ssh -N -L 5000:127.0.0.1:5000 user@server`，换成自己的用户名和主机，保持终端连接，再打开本机地址。
- **可信局域网**。启用 Web 且省略 `web_host` 时，默认监听 `0.0.0.0:5000`。限制防火墙来源，在浏览器输入宿主机实际的私有 IPv4 地址，例如 `http://192.168.1.7:5000/`。不要把 `0.0.0.0` 填进浏览器。HTTP 明文传输，只在可信网络使用。
- **HTTPS 反向代理**。遵循[远程访问说明](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#远程访问)配置固定的 `web_public_origin` 和窄范围的 `web_trusted_proxies`。启用后，管理页仅接受已配置代理发来的请求。不要把 HTTP 端口暴露到公网。

## 升级与备份

先用 `docker compose stop` 停机。备份以下内容，记录原目录、项目名、自定义挂载和镜像标签。只保留下载文件无法恢复授权和待处理任务。

| 位置 | 需要保留的内容 |
| --- | --- |
| `config.yaml`、`data.yaml` | 配置、读取游标、重试记录。两者都应是可写的普通文件 |
| 卷 `state` → `/state` | 用户授权目录及单文件挂载中断后的恢复记录 |
| 卷 `keys` → `/keys` | 与授权配对的密钥。保护备份，切勿公开 |
| 卷 `sessions` → `/app/sessions` | Bot 会话、投递记录、监听和 Web 任务状态 |
| `downloads/`、`temp/`、`log/` | 保存下载内容和隐藏的 `.tdl-*` 文件。按需保留临时文件和日志 |

从旧部署升级时，将[发布版 Compose 文件](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/docker-compose.yaml)与原文件逐项合并，保留原项目名和挂载。修改版本时同步调整文件中的镜像标签。重做第 3 步的检查和第 4 步的启动，核对授权、游标和一条小任务。**不要运行 `docker compose down -v`**。禁止多个实例同时写入同一份配置或会话。

- 从旧 Pyrogram 用户会话迁移时，备份后移开 `media_downloader.session` 及其 SQLite 辅助文件，保留 Bot 会话，再重新登录。旧的 `telegram_schedule: legacy` 改为 `priority` 或 `single`。见[升级与恢复](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#升级与恢复)。
- 默认的两个 YAML 单文件挂载支持中断恢复。需要原子替换时，用 `./settings:/app/settings` 替换这两条挂载，将两个文件一起移入 `settings/`，给服务设置 `TMD_CONFIG_DIR=/app/settings`。终端登录路径同步改为 `--config /app/settings/config.yaml`。
- 若共享目录同时不支持禁止覆盖的原子改名和硬链接，先停机、备份并迁移文件与断点。下载[可选命名卷配置](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.0/docker-compose.media.yaml)，之后每条命令都用 `docker compose -f docker-compose.yaml -f docker-compose.media.yaml` 开头。旧文件不会自动迁入新卷。

## 常见故障

| 现象 | 先检查什么 |
| --- | --- |
| 提示挂载源不存在或变成目录 | 在 Compose 文件旁预先创建两个 YAML 文件，确认文件名、权限和类型。已有内容先备份 |
| 浏览器连接失败 | 确认已启用 Web、替换管理密码占位符、端口未占用，Desktop 已启用 Host 网络。端口冲突时改 `web_port` 并同步修改访问地址和隧道两端 |
| HTTP 403 或 `invalid_origin` | 使用发布版 Host 网络和相同的端口。本机使用 `127.0.0.1`，局域网使用数字私有 IPv4。直接 HTTP 不接受代理转发头。返回 403 时先核对地址、来源和端口，不要重置 Telegram 会话 |
| 登录或下载超时 | 检查容器能否到达代理及其端口。能拉取镜像并不代表 Telegram 能连通 |
| 重建后要求重新登录 | 停机检查项目名、三个命名卷及实际挂载。先找回原来的授权与配对密钥 |
| 文件下载完却反复重试 | 核对空间、写权限、隐藏断点文件和挂载能力。若开启网盘上传，也检查网盘回执和同名文件 |

反馈问题时遮盖密码、二维码、验证码、令牌、授权文件及私有链接。[历史教程与修订记录](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker/_history)
