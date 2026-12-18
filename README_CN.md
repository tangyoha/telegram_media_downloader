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

批量模式从 `config.yaml` 读取聊天和消息范围，完成后退出。Bot 模式接收授权用户的私聊命令和链接。两种入口通过本机 IPC v2 共用一个 Rust 用户会话。Python 管理过滤、命名、进度、网盘和 Web 界面，Pyrogram 仅处理 Bot。[Rust 引擎](https://github.com/tangyoha/tmd-grammers/blob/dev/README_CN.md)固定为 `tmd-grammers==0.6.1`。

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

以下例子选择 [MiniOS News 第 354 条消息](https://t.me/minios_news/354)。范围包含两个端点，`end_message_id: 0` 表示不限制终点。把 7897 改为实际监听的本机 SOCKS5 或混合端口。代理只支持回环地址，不含账号密码，不依赖系统代理。

```yaml
telegram_backend: rust_ipc
telegram_schedule: priority
enable_web: false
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

在终端运行 `python media_downloader.py`。首次按提示输入 [API ID 和 Hash](https://my.telegram.org/apps)、手机号、验证码及必要的两步验证密码。可设置正整数 `telegram_user_id` 绑定账号。之后使用同一系统用户和配置目录。每个授权只启动一个实例。

- `chat_id` 可为公开用户名、带符号的数字 ID 或收藏夹 `me`。`limit` 限制每次读取的历史数量，`download_filter` 支持[过滤表达式](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter)。下载器会更新起点和 `data.yaml`，不要手动清空重试列表。
- 要启用 Bot，填写 `bot_token`、`api_id` 和 `api_hash`。只使用 Bot 时设 `chat: []`。默认只允许所有者。Bot 使用独立授权，Python 3.15 上使用纯 Python 加密。
- Web 默认关闭。启用时配置 `enable_web: true` 和 `web_login_secret`，在 `http://127.0.0.1:5000` 以 `root` 登录。建议只允许本地访问。
- 升级时去掉 `download_engine`。旧 Pyrogram 用户后端和 `legacy` 调度已退役。`priority` 是默认调度，`single` 一次下载一个文件。先停机备份，移开旧用户会话 `media_downloader.session` 及其 SQLite 辅助文件，保留 Bot 会话、原账本、下载进度和文件。

### 升级与恢复

- `after_upload_telegram_delete` 只接受 YAML 布尔值。保留本地副本请显式写 `false`，不要加引号。旧版默认值仍为 `true`。
- 升级后请检查包含日期字样的旧监听条件。已保存的旧表达式可能已被改写，程序无法自动还原原文。撤权后重新授权若出现监听环，涉及的规则暂停并保留游标。用 `/stop` 移除冲突规则，再重启或重新注册。
- 复制或重传内容超出发送账号的限制时会报错。请先检查原文、实体和追加内容。频道改名后，只有已确认且能验证同一载荷的投递才可复用。旧账本首次遇到路径冲突时需核对并恢复原路径，保留账本，避免重复发送。
- 迁移下载时保留隐藏的 `.tdl-*` 文件。旧文件缺少身份凭证时，上传后会保留。Bot 直接收到附件时，遇到同名同大小文件会先下载到私有临时目录逐块比较。内容相同才跳过，内容冲突会报错并保留旧文件。

## Docker

Linux 使用 Compose v2，提前准备两个 YAML 文件和匹配 CPU 的 manylinux wheel。以下第三条仅在尚无授权时交互执行。按实际代理端口调整。

```console
docker compose build --build-arg TMD_WHEEL_SOURCE=candidate
docker compose run --rm --no-deps telegram_media_downloader python media_downloader.py --check-runtime
docker compose run --rm --no-deps telegram_media_downloader python -m tmd_grammers.login --config config.yaml --proxy-port 7897
docker compose up -d --no-build --pull never
```

Compose 使用主机网络，代理需在同一网络命名空间内可达。Docker Desktop 要先支持主机网络，或使用共享网络命名空间的本地代理。`/state`、`/keys`、`/app/sessions` 为独立持久卷。宿主机下载、日志、临时文件、配置和进度分别挂载。升级时保留这些卷，同时备份授权和密钥。正式发行后默认构建会从 PyPI 安装固定版本。

Linux 保存文件时优先使用禁止覆盖的原子改名。若挂载点不支持该操作，下载及摘要文件可使用同目录硬链接。若两种操作都不支持，先停机、备份并迁移原有文件与断点，后续每条 Compose 命令都使用 `docker compose -f docker-compose.yaml -f docker-compose.media.yaml`。这个可选配置改用独立命名卷，宿主机原下载目录不会自动迁移。若硬链接提交途中断电，发现多个链接时应停机核对文件身份与摘要，避免直接覆盖或续写。

## 其他配置项

- **media_types** - 要下载的媒体类型，您可以更新要下载的媒体类型，它可以是一种或任何可用类型。
- **file_formats** - 已启用的 `audio`、`document`、`video` 各需配置非空格式列表。需要该类所有格式时显式设置 `[all]`。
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
- **max_download_task** - 最大任务下载任务个数，默认为5个。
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

![Web](./screenshot/web_ui.gif)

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
