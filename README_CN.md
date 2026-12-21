<h1 align="center">电报资源下载</h1>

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
  <a href="https://github.com/tangyoha/telegram_media_downloader/issues">报告bug</a>
  <span> · </span>
  帮助: <a href="https://github.com/tangyoha/telegram_media_downloader/discussions">讨论</a>
  <span> & </span>
  <a href="https://t.me/TeegramMediaDownload">电报讨论群</a>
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
      <sub>赞助商</sub><br />
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank"><strong>Swiftproxy</strong></a> 提供覆盖全球 220 多个地区的 9000 万+ 优质住宅 IP，支持动态和静态住宅代理，帮助用户实现跨地区 Telegram 访问和媒体下载。住宅代理流量永不过期，用完为止。提供免费测试，使用优惠码 <code>PROXY90</code> 可享 9 折优惠。
    </td>
  </tr>
</table>

## 3.0.0 发布候选

通过 Web 创建下载、转发和监听任务，也可以在 `config.yaml` 中设置批量下载范围，或向 Bot 发送命令和链接。三种入口使用同一份 Rust 用户授权。Python 负责配置、过滤、命名、进度和网盘。Pyrogram 仅处理 Bot。此候选版需要 [Rust 引擎](https://github.com/tangyoha/tmd-grammers/blob/dev/README_CN.md) `tmd-grammers==0.7.0`。

## 安装

- Windows x64 免安装包解压后保留整个 `tdl` 目录。在其中执行 `.\tdl.exe --check-runtime`。下文的 `python media_downloader.py` 可换为 `.\tdl.exe`。
- 源码运行支持 CPython 3.11 至 3.15。引擎构建目标为 Windows x64、Linux x86_64 和 arm64（glibc 2.28 以上）、macOS Intel 和 Apple Silicon（至少 11，另需满足解释器要求）。核对 `SHA256SUMS` 后，将[对应平台的引擎 wheel](https://github.com/tangyoha/tmd-grammers/blob/dev/README_CN.md#安装) 放入 `wheelhouse/`。
- 执行 `python -m venv .venv`。PowerShell 用 `.\.venv\Scripts\Activate.ps1` 激活，Linux 和 macOS 用 `. .venv/bin/activate`。

```console
python -m pip install -r runtime-requirements.txt
python -m pip install --only-binary=:all: --no-index --find-links=wheelhouse -r requirements-rust.txt
python media_downloader.py --check-runtime
```

离线检查在临时目录验证模板、Web 资源、Rust 进程、IPC 握手和加密存储，不连接 Telegram。引擎正式发布后可执行 `python -m pip install -r requirements.txt` 一次安装。通过 `python -m pip install .` 安装还会提供 `telegram-media-downloader` 命令。

## 配置与运行

首次使用把[配置模板](examples/config.example.yaml)和[进度模板](examples/data.example.yaml)复制到工作目录，分别命名为 `config.yaml` 和 `data.yaml`。Windows 包在 `tdl` 目录提供模板。升级前先备份原文件，避免覆盖旧进度。

### 网页登录

Web 默认关闭。要从浏览器配置新实例，可以从下面的 `config.yaml` 开始。先把示例密码换成独立的随机管理密码，至少 12 个字符。`chat: []` 表示启动时不自动读取频道历史。

```yaml
chat: []
enable_web: true
web_login_secret: "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
```

1. 在模板所在目录运行 `python media_downloader.py` 或 `.\tdl.exe`。容器见下方 Docker 说明。浏览器打开 [本机管理页](http://127.0.0.1:5000/)，输入管理密码。
2. 首次使用时在设置中填写 [Telegram API ID 和 API Hash](https://my.telegram.org/apps)。可从登录页直接配置代理。选择扫码后，在手机 Telegram 的「设置 → 设备 → 连接桌面设备」中扫描。也可输入带国家代码的手机号，按提示在 Telegram 或其他指定渠道查收验证码。两种方式都支持两步验证密码。
3. 登录后在任务页创建下载、转发或监听。锁定网页仅结束这次管理会话。保存的 Telegram 授权会在重启后复用，每个配置目录只运行一个实例。Windows 请使用原 Windows 账户。Unix 请备份私有授权目录和匹配的密钥。
4. 设置页仅保存显式修改，缺省值留在内存。空白密钥框保留原值。遇到文件已更新提示，重新载入后再编辑。保存后若提示重启，请重启下载器。已有配置可对照[完整模板](examples/config.full.example.yaml)。

仅允许本机通过 HTTP 访问。远程登录可在自己电脑执行 `ssh -N -L 5000:127.0.0.1:5000 user@server` 再打开本机管理页。使用反向代理时配置固定的 `web_public_origin`，如 `https://downloads.example.org`，以及 `web_trusted_proxies`，如 `["127.0.0.1/32"]`。只信任实际的代理地址。代理须覆盖 `Host` 为该域名及对应的非默认端口，并覆盖 `X-Forwarded-Proto` 为 `https`。不要将 HTTP 端口暴露到公网。

### Web 下载中断后如何继续

Web 创建的单条本地下载会在重启后自动继续。保留同一账号的会话目录和下载目录。程序会重新读取消息，由 Rust 校验已下载的分片。旧版本未登记的任务仍需重新提交一次链接。

- 单独暂停或全局暂停时未完成的 Web 下载，重启后显示为单项暂停。点击该任务的“继续”即可恢复。已停止或已完成的任务不会重新启动。
- 如果来源、附件、保存位置或命名规则有变化，任务会停止自动恢复。核实当前设置后再重试，或者移除任务。移除记录不会删除已下载文件。
- 开启网盘上传时不自动重放下载。Bot、YAML 和一次性转发使用自己的处理流程。监听规则仍单独保存。

### 批量下载与终端登录

下面的范围只含 [MiniOS News 第 354 条消息](https://t.me/minios_news/354)。两个端点都包含在内，`end_message_id: 0` 表示不限终点。省略 `proxy` 表示直连。

```yaml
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

关闭 Web 时在终端执行 `python media_downloader.py`，按需输入 [API 凭证](https://my.telegram.org/apps)、手机号、验证码和两步验证密码。可用 `telegram_user_id` 限定账号。已有绑定、授权损坏或被其他实例占用时，请先检查原授权、密钥和进程。

- `chat_id` 可为公开用户名、带符号的数字 ID 或收藏夹 `me`。`limit` 限制每次读取的历史数量，`download_filter` 支持[过滤表达式](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter)。下载器会更新起点和 `data.yaml`，不要手动清空重试列表。
- 要启用 Bot，填写 `bot_token`、`api_id` 和 `api_hash`。只使用 Bot 时设 `chat: []`。默认只允许所有者。Bot 使用独立授权，Python 3.15 上使用纯 Python 加密。
- `proxy` 沿用主干的 `scheme`、`hostname`、`port` 和可选的 `username`、`password`。支持 SOCKS4、SOCKS5 和 HTTP CONNECT。SOCKS4 只能发送用户 ID。用户登录、下载、重连与 Bot 共用设置。省略或设为 `null` 即直连。旧 `py_proxy` 仍可读取，两套配置冲突时需先消除冲突。
- 老配置中可识别的 `download_engine` 和 `telegram_backend` 保留原值，运行时使用 Rust。`telegram_schedule: legacy` 已退役，请改为 `priority` 或 `single`。先停机备份，移开旧用户会话 `media_downloader.session` 及其 SQLite 辅助文件，保留 Bot 会话、原账本、下载进度和文件。

### 升级与恢复

- `after_upload_telegram_delete` 只接受 YAML 布尔值。现在省略该项会保留 Telegram 重新上传的本地副本。旧版省略该项时会清理副本。需要沿用旧行为时请显式设置 `true`，仅在上传确认成功后清理。已有的 `true` 和 `false` 均继续生效。网盘使用独立的清理开关。
- `operation_payload_mismatch` 这条消息与已有投递记录冲突，本次未再次发送。请核对目标和原投递方式，勿清空投递记录。同一条消息改用其他方式发往原目标，或消息内容变化，都可能触发保护。发生冲突时，重新上传的本地副本会保留。
- 升级后请检查包含日期字样的旧监听条件。已保存的旧表达式可能已被改写，程序无法自动还原原文。撤权后重新授权若出现监听环，涉及的规则暂停并保留游标。用 `/stop` 移除冲突规则，再重启或重新注册。
- 复制或重传内容超出发送账号的限制时会报错。请先检查原文、实体和追加内容。频道改名后，只有已确认且能验证同一载荷的投递才可复用。旧账本首次遇到路径冲突时需核对并恢复原路径，保留账本，避免重复发送。
- 迁移下载时保留隐藏的 `.tdl-*` 文件。旧文件缺少身份凭证时，上传后会保留。Bot 直接收到附件时，遇到同名同大小文件会先下载到私有临时目录逐块比较。内容相同才跳过，内容冲突会报错并保留旧文件。

## Docker

Linux 使用 Compose v2。准备两个 YAML 文件和匹配 CPU 的 manylinux wheel。按上文开启 Web 后直接启动容器。

```console
docker compose build --build-arg TMD_WHEEL_SOURCE=candidate
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose up -d --no-build --pull never
```

如需终端首次登录，关闭 Web，在 `up` 之前交互执行 `docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml`。Compose 使用主机网络，代理须在该网络命名空间内可达。Docker Desktop 需要启用主机网络。`/state`、`/keys`、`/app/sessions` 为持久卷。升级时保留这些卷，备份授权、密钥、配置与进度。引擎正式发行后，默认构建将从 PyPI 安装固定版本。

Linux 保存文件时优先使用禁止覆盖的原子改名。若挂载点不支持该操作，下载及摘要文件可使用同目录硬链接。若两种操作都不支持，先停机、备份并迁移原有文件与断点，后续每条 Compose 命令都使用 `docker compose -f docker-compose.yaml -f docker-compose.media.yaml`。这个可选配置改用独立命名卷，宿主机原下载目录不会自动迁移。若硬链接提交途中断电，发现多个链接时应停机核对文件身份与摘要，避免直接覆盖或续写。

## 其他配置项

- **media_types** - 要下载的媒体类型，您可以更新要下载的媒体类型，它可以是一种或任何可用类型。
- **file_formats** - 省略时按运行时默认值匹配。显式设置的启用类型需要非空列表。`[all]` 表示全部格式。
- **save_path** - 你想存储下载文件的根目录
- **file_path_prefix** - 存储文件子文件夹，列表的顺序不定，可以随机组合
  - `chat_title`      - 聊天频道或者群组标题, 如果找不到标题则为配置文件中的`chat_id`
  - `media_datetime`  - 资源的发布时间
  - `media_type`      - 资源类型，类型查阅 `media_types`
- **upload_drive** - 您可以将文件上传到云盘
  - `enable_upload_file` - [必填]启用上传文件，默认为`false`
  - `remote_dir` - [必填]你上传的地方
  - `upload_adapter` - [必填]上传文件适配器，可以为`rclone`、`aligo`（需另装可选依赖）。如果为`rclone`，则支持rclone所有支持上传的服务器，如果为aligo，则支持上传阿里云盘
  - `rclone_path`，如果配置`upload_adapter`为`rclone`则为必填，`rclone`的可执行目录，查阅 [如何使用rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone)
  - `before_upload_file_zip` - 上传前压缩文件，默认为`false`
  - `after_upload_file_delete` - 确认上传成功后删除文件，默认为 `false`。压缩包写入独立临时目录，rclone 遇到无法核对内容的同名文件会保留本地文件
- **file_name_prefix** - 自定义文件名称,使用和 **file_path_prefix** 一样
  - `message_id` - 消息id
  - `file_name` - 文件名称（可能为空）
  - `caption` - 消息的标题（可能为空）
- **file_name_prefix_split** - 自定义文件名称分割符号，默认为` - `
- **并发** 由引擎自动调度。旧的 `max_download_task` 和 `max_concurrent_transmissions` 仅作为正整数上限生效。默认 `priority` 最多准入 4 个文件，`single` 只准入 1 个，连接数硬上限为 8。实际并发随任务和网络变化。
- **hide_file_name** - 是否隐藏web界面文件名称，默认`false`
- **web_host** - web界面地址
- **web_port** - web界面端口
- **language** - 应用语言，默认为英文(`EN`),可选`ZH`（中文）,`RU`,`UA`
- **web_login_secret** 开启 Web 时必须配置独立的非空字符串密码。
- **log_level** - 默认日志等级，请参阅 `logging._nameToLevel`
- **forward_limit** - 限制每分钟转发次数，默认为33，默认请不要修改该参数
- **allowed_user_ids** - 允许哪些人使用机器人，默认登录账号可以使用，带@的名称请加单引号
- **date_format** - 支持自定义配置file_path_prefix中media_datetime的格式，具体格式查看 [python-datetime](https://docs.python.org/zh-cn/3/library/time.html)
- **enable_download_txt** 启用下载txt文件，默认`false`

<details>
<summary>界面示例</summary>

前端源码在 [frontend](frontend)。修改后进入该目录执行 `npm ci --ignore-scripts` 和 `npm run build`。设置 `Q_BROWSER` 为 Chrome 路径、`PYTHON` 为已安装依赖的解释器后，`npm test` 使用隔离数据检查浏览器交互。

![Bot](./screenshot/bot.gif)

</details>

## 贡献

### 贡献指南

通读我们的[贡献指南](./CONTRIBUTING.md)，了解我们的提交流程、编码规则等。

### 想帮忙？

想要提交错误、贡献一些代码或改进文档？出色的！阅读我们的 [贡献指南](./CONTRIBUTING.md)。

### 行为守则

帮助我们保持 Telegram Media Downloader 的开放性和包容性。请阅读并遵守我们的[行为准则](./CODE_OF_CONDUCT.md)。


### 赞助

<p>
<img alt="Code style: black" style="width:30%" src="./screenshot/alipay.JPG">
<img alt="Code style: black" style="width:30%" src="./screenshot/wechat.JPG">
</p>
