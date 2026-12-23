<h1 align="center">Telegram Media Downloader</h1>

<p align="center">
<a href="https://github.com/tangyoha/telegram_media_downloader/actions"><img alt="Application CI" src="https://github.com/tangyoha/telegram_media_downloader/actions/workflows/ci.yml/badge.svg"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/blob/master/LICENSE"><img alt="License: MIT" src="https://black.readthedocs.io/en/stable/_static/license.svg"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/releases">
<img alt="Release" src="https://img.shields.io/github/v/release/tangyoha/telegram_media_downloader?display_name=tag">
</a>
</p>

<h3 align="center">
  <a href="./README.md">English</a><span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/discussions/categories/ideas">新功能请求</a>
  <span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/issues">报告问题</a>
  <span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/discussions">讨论</a>
  <span> & </span>
  <a href="https://t.me/TeegramMediaDownload">电报讨论群</a>
</h3>

将 Telegram 媒体保存到本地或网盘。支持网页粘贴链接、按配置批量下载和 Bot 命令。

**[🤖 AI 安装](#让-ai-帮你安装) · [快速开始](#快速开始) · [登录](#登录) · [批量下载](#批量下载) · [Bot](#bot) · [文件怎么排队](#文件怎么排队) · [升级与恢复](#升级与恢复)**

> [Telegram Media Downloader 3.0.0](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.0) 使用 [tmd-grammers 0.7.0](https://pypi.org/project/tmd-grammers/0.7.0/)。Windows 免安装包和 Docker 镜像已包含引擎。

<table>
  <tr>
    <td align="center" valign="middle" width="220">
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank">
        <img src="./screenshot/swiftproxy_logo.png" alt="Swiftproxy" width="185" />
      </a>
    </td>
    <td valign="middle">
      <sub>赞助商</sub><br />
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank"><strong>Swiftproxy</strong></a> 提供覆盖全球 220 多个地区的 9000 万+ 优质住宅 IP，支持动态和静态住宅代理，帮助用户实现跨地区 Telegram 访问和媒体下载。住宅代理流量永不过期，用完为止。提供免费测试，使用优惠码 <code>PROXY90</code> 可享 9 折优惠。
    </td>
  </tr>
</table>

![Web 任务列表与下载详情，使用示例数据](./screenshot/task-queue.png)

**Web 新版预览（v3.0.0 之后的版本）** 任务队列铺满窗口。桌面端的列表和右侧详情各自滚动，顶部工具栏始终可见。

Web 界面默认跟随浏览器语言，支持简体中文、英语、俄语和乌克兰语。登录前后都能在右上角切换语言。选择只保存在当前浏览器，选「跟随浏览器」即可恢复自动识别。

| 你想做什么 | 从哪里开始 |
| --- | --- |
| 下载一条消息，查看进度，暂停或继续 | 打开 Web，在「新建任务」中粘贴消息链接 |
| 按频道、消息范围或文件类型批量下载 | 编辑 `config.yaml` 的 `chat` 列表 |
| 在手机上发链接、转发消息或监听新消息 | 给自己的 Bot 发链接或命令，也可以在 Web 管理转发和监听 |

三个入口共用同一份 Telegram 用户授权。Rust 负责用户登录、消息读取和媒体传输，Python 负责排队、过滤、命名、进度和网盘。Bot 使用独立的 Pyrogram 会话。

## 让 AI 帮你安装

将下面这句话复制给 Codex、Claude Code、Cursor 等支持终端操作的 AI 助手。

```text
请帮我安装并启动 https://github.com/tangyoha/telegram_media_downloader，自动识别操作系统和架构，按照项目 README 选择合适的安装方式，安装所需依赖，保留已有配置和数据，启用 Web 管理界面（新安装默认监听 0.0.0.0:5000，生成独立的随机管理密码），完成运行检查后告诉我访问地址和管理密码的获取方式，Telegram 登录由我自行完成。
```

## 快速开始

选择 [Windows 免安装包](#windows)、[Docker](#docker) 或 [源码运行](#源码运行)。**已有配置的用户先备份，保留原来的 `config.yaml` 和 `data.yaml`。**

首次使用时，把[配置模板](./examples/config.example.yaml)和[进度模板](./examples/data.example.yaml)复制到工作目录，分别命名为 `config.yaml` 和 `data.yaml`。Windows 包内已提供这两个模板。

要用浏览器登录，先把下面的示例密码换成至少 12 个字符的独立随机密码，再保存到 `config.yaml`。管理密码只用于打开网页，请勿填写 Telegram 两步验证密码。`chat: []` 表示启动时不自动下载频道历史。

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
```

Web 默认关闭。源码版 Docker Bridge 请按 [Docker](#docker) 小节设置。直接运行或使用 Host 网络时，启用后默认监听所有 IPv4 网卡（`0.0.0.0:5000`）。本机打开 [http://127.0.0.1:5000/](http://127.0.0.1:5000/)，同一可信局域网的其他设备使用下载器所在主机的内网 IP，例如 `http://192.168.1.7:5000/`。**只允许本机访问时，在配置中增加 `web_host: 127.0.0.1`。**

只在终端运行时可保留 `enable_web: false`，按[批量下载](#批量下载)配置频道，启动后根据提示登录。

### Windows

把 [Windows x64 免安装包](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.0/telegram-media-downloader-3.0.0-windows-x64.zip) 和 [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.0/SHA256SUMS) 下载到同一目录。在该目录打开 PowerShell，运行以下校验命令。校验通过后再解压。

```powershell
$zip = 'telegram-media-downloader-3.0.0-windows-x64.zip'
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$expected = (Get-Content -LiteralPath .\SHA256SUMS -Raw).Trim()
if ($expected -eq "$hash  $zip") { 'SHA-256 OK' } else { throw 'SHA-256 mismatch' }
```

解压后保留整个 `tdl` 目录。首次安装时，在 `tdl` 内把 `config.example.yaml` 和 `data.example.yaml` 分别复制为 `config.yaml` 和 `data.yaml`，按上文完成配置。在 `tdl` 目录打开 PowerShell 运行以下命令。

```powershell
.\tdl.exe --check-runtime
.\tdl.exe
```

检查通过并启动后，前往[本机管理页](http://127.0.0.1:5000/)。

### Docker

#### 已发布的 3.0.0 镜像，使用 Host 网络

在 Linux x86_64 或 arm64 上使用 Docker Compose v2。下载 [v3.0.0 的 Compose 文件](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/docker-compose.yaml)，保存为 `docker-compose.yaml`。**启动前**，请在同一目录准备 `config.yaml` 和 `data.yaml`。首次安装可使用上面的两个模板。此文件从 Docker Hub 拉取 `tangyoha/telegram_media_downloader:3.0.0`。

在该目录依次执行以下命令。镜像拉取和运行时检查均成功后再启动。

```sh
docker compose pull telegram_media_downloader
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
```

#### 本分支源码构建，默认 Bridge

这个模式适合 Docker Desktop 和 Linux 上的本机管理，**需要用此分支构建，3.0.0 镜像不含此修复**。从完整源码目录运行，先准备前面的两个 YAML 文件和管理密码。保留容器内的 `web_host: 0.0.0.0`、`web_port: 5000` 默认值，不设置 HTTPS 代理字段。只在宿主机回环地址发布端口，无需转发容器或 Desktop 的 Host 网络开关。

如要用 15000 端口，在源码目录的 `.env` 中添加或修改一行 `TMD_WEB_PORT=15000`，保留其他设置。未指定时宿主机使用 5000，即使关闭 Web，Compose 仍会预留此端口。

```sh
docker compose config --quiet
docker compose build
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build
```

以上例子用浏览器打开 [http://127.0.0.1:15000/](http://127.0.0.1:15000/)，或访问 `/api/health` 确认管理页可达。外部端口必须与浏览器地址及 SSH 隧道两端一致。已有自定义容器端口时，将 `.env` 的 `TMD_WEB_INTERNAL_PORT` 设为现有 `web_port`，例如 8050。

- **Telegram 出站代理**仅在需要时设置。Bridge 下的 `127.0.0.1` 指容器自己。[Docker Desktop](https://docs.docker.com/desktop/features/networking/networking-how-tos/#i-want-to-connect-from-a-container-to-a-service-on-the-host) 连接宿主机代理时，`proxy.hostname` 填 `host.docker.internal`，`proxy.port` 填实际端口。原生 Linux 可取消 Compose 里 `extra_hosts` 的注释，并确保代理监听容器可达的接口，限制来源。同网络的代理容器可用服务名与内部端口。拉镜像使用的代理由 Docker 单独配置。
- **遇到 403** 时检查镜像版本、访问地址、端口和来源。仅接受来自容器回环或唯一私有 IPv4 默认网关的本机地址请求。保留 `127.0.0.1` 发布限制，不能只靠网关判定访问者。建议使用更新的 Docker Engine，参见[旧版本端口发布限制](https://docs.docker.com/engine/network/port-publishing/#publishing-ports)。
- **需要 Host 网络、局域网直连或 HTTPS 反向代理**时，以上每条命令改用 `docker compose -f docker-compose.host.yaml` 开头。这个文件单独使用。若原配置依赖 Host 网络，升级时可先沿用该模式。

#### 升级与持久化

**从旧版升级时，请保留原目录、Compose 项目名和自定义挂载**，以便继续使用原来的数据卷。不要执行 `docker compose down -v`，它会删除项目的数据卷。

发布版和源码版 Host 文件在 [Docker Desktop 4.34 及以上](https://docs.docker.com/engine/network/drivers/host/#docker-desktop) 需先启用 Host 网络。登录后请保留 `/state`、`/keys` 和 `/app/sessions` 对应的卷，以及宿主机上的配置、进度和 `downloads/`。在 Host 模式下，可通过宿主机的私有 IPv4 地址从可信局域网访问。跨网络访问请使用 [SSH 隧道或 HTTPS 反向代理](#远程访问)。

需要原子替换时，建议把两个 YAML 文件放到同一个宿主机目录，用 `./settings:/app/settings` 替换 Compose 中的两条单文件挂载，并给服务设置环境变量 `TMD_CONFIG_DIR=/app/settings`。下方终端登录命令的配置路径也改为 `/app/settings/config.yaml`。原单文件挂载仍可用，写入中断会在 `/state` 保留私有恢复记录。请持久化并保护该卷，遇到人工修改冲突时先备份文件和恢复记录，再处理差异。不要让两个实例共用一份可写配置。

<details>
<summary>容器首次通过终端登录</summary>

关闭 Web。在 `docker compose up` 之前执行下面的命令，按提示完成登录。

```sh
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml
```

</details>

### 源码运行

使用 CPython 3.11–3.15 和 [v3.0.0 源码](https://github.com/tangyoha/telegram_media_downloader/tree/v3.0.0)。在项目根目录准备好两个 YAML 文件。执行 `python -m venv .venv` 新建虚拟环境，再用 PowerShell 的 `.\.venv\Scripts\Activate.ps1` 或 Linux、macOS 的 `. .venv/bin/activate` 激活环境。

```sh
python -m pip install -r requirements.txt
python media_downloader.py --check-runtime
python media_downloader.py
```

`--check-runtime` 在临时目录离线验证配置模板、Web 资源、Rust 进程、IPC 通信和加密存储，不连接 Telegram。

#### 引擎安装包

源码安装时，pip 会按 [`requirements-rust.txt`](./requirements-rust.txt) 锁定的版本从 [PyPI 下载 tmd-grammers 0.7.0](https://pypi.org/project/tmd-grammers/0.7.0/#files)。支持 Windows x64、Linux x86_64 和 arm64（glibc 2.28+）、macOS Intel 和 Apple Silicon（macOS 11+，同时满足 Python 版本要求）。如需安装 `telegram-media-downloader` 命令，在项目根目录运行 `python -m pip install .`。

<details>
<summary>开发者测试尚未发布的引擎</summary>

请使用独立的新环境。从同一次已审核的[引擎 CI 构建](https://github.com/tangyoha/tmd-grammers/actions/workflows/ci.yml)中下载 `tmd-wheels` 和 `tmd-native`，选择符合目标平台和锁定版本的 wheel，用 `tmd-native/SHA256SUMS` 核对 SHA-256。只把校验通过的目标文件放入 `wheelhouse/`。

```sh
python -m pip install -r runtime-requirements.txt
python -m pip install --only-binary=:all: --no-index --find-links=wheelhouse -r requirements-rust.txt
```

本地构建 Docker 镜像时，请选用匹配容器架构的 Linux wheel，在源码根目录执行 `docker compose build --build-arg TMD_WHEEL_SOURCE=candidate`。

</details>

## 登录

1. 打开 [http://127.0.0.1:5000/](http://127.0.0.1:5000/)，输入管理密码。首次使用在「设置」中填入自己的 [API ID 和 API Hash](https://my.telegram.org/apps)。需要代理时可在登录页直接设置。
2. **扫码**时打开手机 Telegram 的「设置 → 设备 → 连接桌面设备」。网页会自动加载二维码，停留在扫码页时会刷新即将过期的二维码。**手机号登录**时输入带国家代码的号码，再通过 Telegram 提示的渠道获取验证码。两种方式都支持两步验证。
3. 打开「新建任务」，选择下载，粘贴你有权访问的消息链接。选择列表中的任务可查看详情、暂停或继续。

锁定网页只结束当前浏览器的管理会话。重启后会复用已保存的 Telegram 授权。每个配置目录只运行一个实例。Windows 下使用原 Windows 账户，Unix 下同时备份授权目录和对应密钥。

### 远程访问

直接使用 HTTP 时，默认允许本机和私有 IPv4 网段（`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`）访问。局域网访问请直接使用主机的私有 IPv4 地址。HTTP 传输未加密，管理密码、验证码和登录会话可能被截获。仅在可信网络使用，并用防火墙限制访问来源。

服务器直接运行或使用 Host 网络时，建议设为 `web_host: 127.0.0.1`。Bridge 保留容器内默认监听地址。在自己的电脑上建立 SSH 隧道，再打开本机地址。

```sh
ssh -N -L 5000:127.0.0.1:5000 user@server
```

使用 HTTPS 反向代理后，管理页仅接受来自已配置代理的请求。将 `web_public_origin` 设为固定外部地址，如 `https://downloads.example.org`。将 `web_trusted_proxies` 限制为实际代理的地址，如 `["127.0.0.1/32"]`。代理须覆盖 `Host` 为外部域名及非默认端口，覆盖 `X-Forwarded-Proto` 为 `https`。不要把 HTTP 端口直接暴露到公网。

## 批量下载

只想下载 [MiniOS News 第 354 条消息](https://t.me/minios_news/354)中的文档时，用下面的列表替换 `chat: []`，保留其他登录设置。起点和终点都包含在内。`end_message_id: 0` 表示一直读到最新消息。

```yaml
chat:
  - chat_id: minios_news
    last_read_message_id: 354
    end_message_id: 354
media_types: [document]
file_formats:
  document: [all]
```

- `chat_id` 支持公开用户名、带符号的数字 ID 和收藏夹 `me`。用 `limit` 限制每次读取的消息数，用 `download_filter` 设置[过滤表达式](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter)。
- 下载器会更新读取位置和 `data.yaml`。保留已有进度和重试列表。若要下载后重新上传到另一个会话，在相应的 `chat` 条目中指定 `upload_telegram_chat_id`。
- 省略 `proxy` 或设为 `null` 时直连。下面是可选的本机代理示例，Docker Bridge 请按 [Docker](#docker) 小节修改主机名，地址和端口要换成当前实例能访问的代理。

```yaml
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 7897
```

用户登录、下载、重连和 Bot 共用代理。支持 `socks5`、`socks4` 和 `http`（CONNECT）。按需添加 `username` 和 `password`，SOCKS4 只支持用户 ID。旧字段 `py_proxy` 仍可读取，若两个字段冲突，请先统一配置。

## Bot

填入 `bot_token`、`api_id` 和 `api_hash`。仅使用 Bot 时可保留 `chat: []`。默认只允许登录账号使用，按需用 `allowed_user_ids` 指定其他用户。Python 3.15 下 Bot 使用纯 Python 加密实现。

| 发给 Bot | 用途 |
| --- | --- |
| 一条消息链接 | 下载对应媒体 |
| `/download https://t.me/minios_news 354 354` | 下载指定范围，包含首尾 |
| `/forward` · `/listen_forward` | 查看历史转发和持续监听的用法 |
| `/stop` · `/help` | 停止任务或查看命令帮助 |

<details>
<summary>查看 Bot 操作示例</summary>

![Bot 操作示例](./screenshot/bot.gif)

</details>

## 文件怎么排队

**一次下载一个文件，多个就绪任务按文件轮流处理。** 假设 A 是普通下载，B 需要下载后重新上传。当两边都有文件就绪时，顺序可以是 `A1 → B1 → A2 → B2`。如果 B1 还在上传，B2 尚未就绪，A 可以继续下载下一份文件。

- 正在下载的文件会完成本轮重试。新任务不会打断它。手动暂停生效后，其他任务可以接手，恢复的任务重新排队。
- 直接复制或原样转发消息不占下载位置。重传相册时各文件轮流下载，收齐后按相册发送。
- 默认自动调度。旧配置中的 `max_download_task` 限制每个任务可提前排队的文件数，不含正在下载的文件。`priority` 最多提前排 4 个，`single` 最多 1 个。`max_concurrent_transmissions` 限制引擎连接数，最多 8 条。两个参数如需填写都要用正整数。
- 旧配置中的 `drop_no_audio_video` 仅为兼容保留。下载和转发时不会据此跳过无声视频。

<details>
<summary>保存位置、文件名、媒体类型和网盘</summary>

按需从[完整模板](./examples/config.full.example.yaml)复制配置。网页只保存显式修改，默认值不会自动写回。密钥框留空会保留旧值。若提示配置已变更，请重新载入后再编辑。若提示重启，请重启下载器。

| 配置 | 用途 |
| --- | --- |
| `media_types`、`file_formats` | 选择媒体类型及扩展名。显式指定时使用非空列表，`[all]` 匹配所有格式 |
| `save_path`、`file_path_prefix` | 保存根目录和子目录顺序。可组合 `chat_title`、`media_datetime`、`media_type` |
| `file_name_prefix`、`file_name_prefix_split` | 组合 `message_id`、`file_name`、`caption`，默认用 `" - "` 分隔 |
| `date_format`、`enable_download_txt` | 设置[日期格式](https://docs.python.org/zh-cn/3/library/datetime.html#strftime-and-strptime-format-codes)，按需另存消息文字 |
| `telegram_forward_mode`、`forward_limit` | 复制 `copy` 或原样转发 `forward`，默认每分钟上限为 33 次 |
| `web_host`、`web_port`、`hide_file_name` | 配置管理页监听地址、端口和文件名显示 |
| `language`、`log_level` | 下载器和 Bot 消息支持 `EN`、`ZH`、`RU`、`UA`，与 Web 界面语言独立。日志级别可单独设置 |

网盘配置放在 `upload_drive` 下。开启 `enable_upload_file`，设置 `remote_dir` 和 `upload_adapter`。可选 [rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone)（检查 `rclone_path`）或另装 `aligo`。`before_upload_file_zip` 在独立临时目录压缩文件。`after_upload_file_delete` 默认关闭，开启后仅在确认上传成功时清理。rclone 遇到无法核对的同名文件会保留本地副本。

</details>

## 升级与恢复

1. **停机并备份**配置、进度、授权和密钥、Bot 会话、投递记录及下载目录，包括隐藏的 `.tdl-*` 文件。从旧版 Pyrogram 用户会话迁移时，移开 `media_downloader.session` 和它的 SQLite 辅助文件，再登录用户账号。可用 `telegram_user_id` 限定账号。
2. 保留旧配置中可识别的 `download_engine` 和 `telegram_backend` 值，用户操作由 Rust 执行。若仍使用 `telegram_schedule: legacy`，请改为 `priority` 或 `single`。
3. **重新上传到 Telegram 后默认保留本地副本**。旧版在省略 `after_upload_telegram_delete` 时会清理文件。如需延续旧行为，显式设置 YAML 布尔值 `true`，仅在确认上传成功后清理。网盘清理使用单独的开关。

### 重启后哪些任务会继续

Web 创建的单条本地下载会在重启后自动继续。保留同一账号的会话目录和下载目录。程序会重新读取消息，由 Rust 校验已下载的分片。旧版本未登记的任务仍需重新提交一次链接。

- 单独暂停或全局暂停时未完成的 Web 下载，重启后显示为单项暂停。点击该任务的“继续”即可恢复。已停止或已完成的任务不会重新启动。
- 如果来源、附件、保存位置或命名规则有变化，任务会停止自动恢复。核实当前设置后再重试，或者移除任务。移除记录不会删除已下载文件。
- 开启网盘上传时不自动重放下载。Bot、YAML 和一次性转发使用自己的处理流程。监听规则仍单独保存。

<details>
<summary>转发冲突、监听规则和旧文件</summary>

- 出现 `operation_payload_mismatch` 表示这条消息与已有投递记录冲突，本次未再次发送。请核对目标和原投递方式，勿清空投递记录。同一条消息改用其他方式发往原目标，或消息内容变化，都可能触发保护。发生冲突时，重新上传的本地副本会保留。
- 升级后请检查包含日期字样的旧监听条件。已保存的旧表达式可能已被改写，程序无法自动还原原文。撤权后重新授权若出现监听环，涉及的规则暂停并保留游标。用 `/stop` 移除冲突规则，再重启或重新注册。
- 复制或重传内容超出发送账号的限制时会报错。请先检查原文、实体和追加内容。频道改名后，只有已确认且能验证同一载荷的投递才可复用。旧账本首次遇到路径冲突时需核对并恢复原路径，保留账本，避免重复发送。
- 迁移下载时保留隐藏的 `.tdl-*` 文件。旧文件缺少身份凭证时，上传后会保留。Bot 直接收到附件时，遇到同名同大小文件会先下载到私有临时目录逐块比较。内容相同才跳过，内容冲突会报错并保留旧文件。

</details>

<details>
<summary>Docker 下载目录不支持原子改名或硬链接</summary>

Linux 保存文件时优先使用禁止覆盖的原子改名。若挂载点不支持该操作，下载及摘要文件可使用同目录硬链接。若两种操作都不支持，先停机、备份并迁移原有文件与断点，后续每条 Compose 命令都使用 `docker compose -f docker-compose.yaml -f docker-compose.media.yaml`。这个可选配置改用独立命名卷，宿主机原下载目录不会自动迁移。若硬链接提交途中断电，发现多个链接时应停机核对文件身份与摘要，避免直接覆盖或续写。

</details>

## 贡献

请先阅读[贡献指南](./CONTRIBUTING.md)和[行为准则](./CODE_OF_CONDUCT.md)。修改 [React 前端](./frontend)后，在该目录执行 `npm ci --ignore-scripts` 和 `npm run build`。设置 `Q_BROWSER` 为 Chrome 路径、`PYTHON` 为已安装依赖的解释器后，可用 `npm test` 在隔离环境测试浏览器交互。

## 赞助

[PayPal](https://paypal.me/tangyoha?country.x=C2&locale.x=zh_XC)

<p>
<img alt="支付宝" style="width:30%" src="./screenshot/alipay.JPG">
<img alt="微信支付" style="width:30%" src="./screenshot/wechat.JPG">
</p>

## Star 趋势图

[![GitHub Star 趋势图](https://api.star-history.com/svg?repos=tangyoha/telegram_media_downloader&type=Date)](https://star-history.com/#tangyoha/telegram_media_downloader&Date)
