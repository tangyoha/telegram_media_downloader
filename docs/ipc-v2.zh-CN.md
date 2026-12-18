# IPC v2 使用说明

主程序 3.0.0 配套 `tmd-grammers 0.6.0`。目标平台为 Windows x64、Linux x86_64 和 arm64、macOS Intel 和 Apple Silicon。两个入口共用一个 Telegram 用户账号。Python 管理下载规则和 Bot，Rust 子进程持有用户授权。安装已构建的 wheel 后，运行主程序无需 Rust 工具链。

[查看 0.4.0 常驻下载实网验收与回滚记录](ipc-v2-0.4.0-verification.zh-CN.md)。[查看 0.3.0 历史架构和 Telegram Desktop 调度对照](ipc-v2-architecture.html)。图中可切换同一 DC、不同 DC、服务端等待三种情况。另见[0.3.0 实测与回归记录](ipc-v2-0.3.0-verification.zh-CN.md)。

```mermaid
flowchart LR
    Config["config.yaml 中的频道和范围"] --> Queue["Python 任务队列与过滤"]
    Operator["获授权的私聊操作者"] --> Bot["Python Bot"]
    Bot -->|链接、范围、监听| Queue
    Bot <-->|独立 Bot 身份| TG["Telegram"]
    Queue -->|异步 SDK| Pipe["本地标准输入输出管道"]
    Pipe <-->|IPC v2| Worker["常驻 Rust 用户进程"]
    Worker <-->|Grammers + 本地 SOCKS5| TG
    Worker -->|分片、校验、恢复| Files["本地下载目录"]
    Worker --> Auth["Windows DPAPI 或 Unix 加密授权"]
    Queue --> State["YAML 进度与 SQLite 账本"]
    Bot -->|直接给机器人的附件| Files
```

IPC 没有额外监听端口。Python 启动子进程一次，后续查询、下载和控制指令复用这对管道。下载期间可以查询消息和暂停任务。Python 中原有的 Web 服务独立运行，设置沿用原项目。

## 离线验收

在主项目的虚拟环境里执行 `python media_downloader.py --check-runtime`。Windows 整包执行 `tdl.exe --check-runtime`。此检查使用独立临时目录、合成账号、真实的 Rust 管道握手和加密存储，不读取正式授权。输出应有 `"engine": "0.6.0"`、`"ipc": 2`、`"reopen": true` 和 `"network": false`。验收正式账号和下载需要另行联网。

## 可选的联网只读验收

以下命令在本地 IPC v2 主项目目录执行。需使用已有 Rust 授权，先正常停止使用同一凭证的其他下载进程。只读脚本不启动真实 Bot，也不会请求验证码或发送消息。默认使用固定的公开频道样本，临时目录中的配置、进度和文件在结束时一并清理。Rust 仍会维护本机的账号缓存。

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py tools\verify_ipc_v2.py --proxy-port 7897
```

参数 `--resume` 会额外下载一份约 82 MB 的公开文档，先中断再重启并核对 SHA-256。`--workdir` 指定存放临时目录的父目录。`--config` 可以指定已有的 YAML，用于核对应用 ID 和可选的用户 ID。加 `--bot-reads` 后，临时读取该文件中的 Bot Token，通过本地混合端口只调用 `getMe`、`getChat`。脚本不消费更新，不处理真实指令。详见[功能验收记录](ipc-v2-verification.zh-CN.md)。

要单独核对论坛话题，可以选用 [Telegram 提供的话题测试群](https://telegram.org/blog/topics-in-groups-collectible-usernames#topics-in-groups)，运行 `& $py tools\verify_ipc_v2.py --proxy-port 7897 --forum TheForum`。可将最后一个参数换成其他允许公开阅读历史的论坛用户名，可按顺序给出最多五个 `--forum`。此模式只做查询，禁止下载、发送和交互式登录。它在最近 60 条历史中查找普通消息及其可读的创建事件。没有可核实的根时返回 `no_readable_forum_root`，不会改成读全群。不要同时传入 `--resume`、`--bot-reads`。

## 启动仅本人可用的下载 Bot

这是独立的实际运行入口，只接受已登录 Rust 账号本人的私聊。按实际路径更改示例。工作目录与原下载器配置目录应分开。需已有用户授权，原 YAML 需有 `api_id`、`api_hash` 和 `bot_token`。同一时间只启动一个占用当前 Rust 授权的实例。

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
$runtime = Join-Path $env:LOCALAPPDATA 'TelegramMediaDownloader\ipc-v2-bot'
& $py -B tools\run_download_bot.py --config .\config.yaml --workdir $runtime --output .\bot-downloads --proxy-port 7897
```

此命令在当前终端持续运行。它从原配置读取身份参数，不复制凭证到运行配置，不启动 Web、配置任务、网盘或现有监听，不修改 Bot 菜单，启动时保持静默。Bot 使用独立会话，仅在本人主动交互后回复。当前模式禁止转发。完整模式仍由 `media_downloader.py` 启动。

- 私聊发送 `/start` 或 `/help`，查看帮助。直接发 `https://t.me/telegram/459` 或媒体附件可下载到本机。
- 发送 `/get_info https://t.me/telegram/459` 查询，或发送 `/download https://t.me/telegram 459 459` 指定首尾范围。带网页预览的链接按文字处理。
- `/stop` 用来停止下载任务。退出程序在当前终端按 Ctrl+C，或从另一个终端在对应运行目录创建空的 `stop.request`。等待 `bot-status.json` 显示 `stopped` 后再启动另一实例。
- `bot-status.json` 包含 Bot 公开用户名、进程、状态、处理计数和队列长度。`completed` 代表已完成的指令处理函数数量，文件完成情况见 Bot 进度和输出目录。重启会清零这些计数。状态文件不记录用户标识或消息正文。

## 按论坛话题限定批量任务

以下例子中 `example_group` 代表可访问的论坛群，41 代表话题创建消息，88 是话题内的普通消息。把这些值换成实际链接。两个数字参数是消息范围，包含首尾，末尾写 0 会读取到最新一条。链接中的消息号用于识别话题，查询单条消息仍用原链接或 `/get_info`。

| 命令 | 会处理的来源 |
| --- | --- |
| `/download https://t.me/example_group 80 120` | 整个群中编号 80 到 120 的消息 |
| `/download https://t.me/example_group/1 80 120` | 仅 General |
| `/download https://t.me/example_group/41 80 120` | 读取创建事件，限定话题 41 |
| `/download https://t.me/example_group/88 80 120` | 查消息 88 的实际话题，示例中为 41 |
| `/download https://t.me/example_group/41/88 80 120` | 明确限定话题 41 |
| `/download https://t.me/example_group/88?thread=41 80 120 file_size > 1MB` | 话题 41 中大于 1 MiB 的文件 |

私有链接 `https://t.me/c/群内编号/话题号/消息号` 也支持，必须有读取权限。普通频道的单编号批量链接维持原范围语义。显式话题与群类型不匹配、来源带 `comment`、范围冲突、锚点不可读或无法核实都会拒绝任务。单条评论链接仍可单独读取。旧 Pyrogram 后端无法确定话题时需改用 Rust。

`/add_filter topic_id == 41` 只检查语法，不保存到下次命令。实际筛选写在本次命令最后或 YAML 对应聊天的 `download_filter` 中，话题号要用整数。来源限制先于表达式判断，即使有 `or` 也只能在限定的话题中选消息。重试应用相同条件，缺失和失败的消息保留重试机会。相册成员缺少说明时，可从同群同话题下可用的其他成员补查，范围之外的成员不会因为提供说明而被下载。补查失败时保留重试。完整模式的 `/forward` 独立解析两个聊天的话题，`/forward_to_comments` 的目的地须为可核实的关联讨论。仅本人下载 Bot 继续禁用外发。

完整模式的 `/listen_forward` 暂不保存按来源话题限定的新监听。旧论坛来源在重启时暂停并保留位置，原操作者以相同条件和模式重新明确登记整个群后才会在本进程继续。若只希望监听某个话题，请保留暂停或使用 `/stop`，不要确认全群。旧目标话题 1 的监听需先停止旧登记，再以不带话题的 General 目标登记。

## 安装与迁移

1. 在独立目录准备 CPython 3.11 至 3.15 和对应架构的 wheel。先对照 SHA256SUMS 校验。Windows 免安装包解压后保留整个 `tdl` 目录，首次运行前将两个 `*.example.yaml` 复制为工作目录的 `config.yaml`、`data.yaml`。源码部署模板在 `examples/` 下。升级前先另存已有的配置、账本、进度和授权，不要拿空模板覆盖。
2. 停止旧进程。如果 `sessions/media_downloader.session` 或相应 SQLite 辅助文件仍在，完整备份并移开这些旧用户文件。保留 `*_bot.session`、`user-v2.db` 及其辅助文件。旧 Pyrogram 用户授权不转换、不双开。
3. 使用默认 `telegram_backend: rust_ipc`，删除 `download_engine`。显式的旧后端和 `telegram_schedule: legacy` 会被拒绝。单频道旧格式会把范围、过滤和目标迁入 `chat`。若重试列表同时在配置和进度里，按聊天去重。若多个频道共用一个顶层 `ids_to_retry`，先将它分配到 `data.yaml` 对应的 `chat` 条目。不要跳过无法确定来源的消息。
4. 生产环境先用 `telegram_user_id` 绑定正整数账号，确认 `telegram_forward_mode`、所有转发目标、上传和监听规则。新环境首次授权在交互终端执行。Web 默认关闭，启用需 `enable_web: true` 和独立的字符串 `web_login_secret`。保留回环地址，避免管理界面对外暴露。

```powershell
py -3.12 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install -r runtime-requirements.txt
& $py -m pip install --only-binary=:all: --no-index --find-links .\wheelhouse -r requirements-rust.txt
& $py media_downloader.py --check-runtime
```

正式 wheel 已发布后可在新环境执行 `python -m pip install -r requirements.txt`。在 Linux、macOS 下按系统实际路径运行 `.venv/bin/python`。容器部署与首次授权见[安装说明](../README_CN.md#docker)。

### 选择调度模式

`telegram_backend: rust_ipc` 使用本机子进程。SDK 按同一输出路径串行，独立文件可以同时准备。引擎中的 DC 指 Telegram 媒体数据中心。

| telegram_schedule | 同时接收的文件 | 每 DC 连接上限 | 新文件分片 | 请求预算 |
| --- | ---: | ---: | ---: | --- |
| priority（默认） | 4 | 媒体 8、普通 1 | 128 KiB | 根据会话回包调节，账号最多 128 片在途 |
| single | 1 | 媒体 8、普通 1 | 128 KiB | 同一套会话反馈与账号上限 |

0.6.0 只提供以上两种调度。配置任务和 Bot 命令都通过同一常驻 Rust 进程调用 `desktop-download`。跨文件复用登录、授权与连接。下载连接空闲 15 秒后回收，有效临时密钥仍保留在进程内。重启会重新协商临时密钥，无需重新输入手机号。每条连接从 4 片开始，最多 16 片。服务端要求等待时账号共享冷却。明确要求停止的错误不会触发旧引擎回退。

`max_download_task` 控制 Python 文件协程数。设置为 1 时也可让多条连接共同下载一个文件。`max_concurrent_transmissions` 进一步限制每 DC 连接数。旧断点按原分片大小验证并续传。连接数、窗口和请求预算都是上限，实际速度还受线路、响应和写盘影响。

私有下载 Bot 启动器默认最多 3 个文件协程，只允许所有者，忽略源配置里的频道计划和上传目标。启动时可用 `--schedule single` 或 `--schedule priority`。以下命令只读取脱敏状态，检查心跳时间、所有者限制、Python 和 Rust 进程创建时间，不启动账号。心跳写入前会向当前 Rust 进程查询状态。

```powershell
& $py tools/run_download_bot.py --status --workdir "$env:LOCALAPPDATA\TelegramMediaDownloader\ipc-v2-bot"
```

状态返回码为 0 表示最近心跳正常，1 表示离线、过期、引擎或进程身份不匹配。默认应同时显示 `engine=desktop-download`、`engine_version=0.6.0`、`network_part_size=131072`、`owner_only=true`。文件重试看 `part_retries`，断线后的协议补发看 `session_replays`，账号冷却剩余时间看 `cooldown_ms`。状态为每次 worker 启动后的累计值。查看一段下载的分片重试、超时、断连、限流应取同一进程的前后差值。

以下是单条公开消息的配置示例。普通启动会写本目录下的配置与进度。初次验收请保持 Bot、转发目标和网盘上传关闭。

```yaml
telegram_backend: rust_ipc
telegram_schedule: priority
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 7897
chat:
  - chat_id: telegram
    last_read_message_id: 459
    end_message_id: 459
media_types: [photo, video, document, audio, voice, video_note]
file_formats:
  audio: [all]
  document: [all]
  video: [all]
file_path_prefix: [chat_title, media_datetime]
```

```powershell
& $py media_downloader.py
```

- **Windows 已有授权**。使用同一 Windows 用户目录下的 `%USERPROFILE%\.telegram_media_downloader\default\grammers.dpapi`。配置下载可省略 API ID 和 API Hash。给出 `api_id` 时会核对身份。可选的 `telegram_user_id` 应为正整数。首个已验证账号会绑定到本地业务账本，重启时必须再次匹配。
- **Linux 与 macOS** 在 `$HOME/.telegram_media_downloader/default` 保存 `grammers.vault` 和 `profile.key`。可将 `TMD_PROFILE_DIR` 和 `TMD_KEY_FILE` 指向私有目录及单独的绝对路径。目录仅用户可访问，密钥权限 0600。密钥须与授权成对保存。不能直接复用 Windows DPAPI 文件。
- **新账号**。在交互式终端首次启动，按提示输入 API ID、API Hash、手机号、验证码和必要的两步验证密码。已有 YAML 提供 API ID 和 API Hash 时无需重复输入这两项。也可以先运行 `python -m tmd_grammers.login --proxy-port 7897 --config .\config.yaml`。正常使用只需一次用户登录，Python 不创建用户 `.session`，也不转换旧会话。
- **代理**。7897 是本机示例端口，配置应对应实际 SOCKS5 或混合监听端口。Rust 只用本机 SOCKS5，支持 `localhost` 与 `127.0.0.1`，无需全局代理或 TUN。已配置 Rust 保存代理且不启用 Bot 时可省略。首次登录及启用 Bot 要显式配置本地代理。
- **Bot**。启用时需要 `bot_token`、`api_id`、`api_hash`。它使用自己的 Bot 会话，负责命令、按钮、进度和发给机器人的附件。用户侧的 Telegram 请求全部交给同一 Rust 进程。正常启动 Bot 会注册菜单并可能发送帮助，要求只读时使用上面的验收脚本。
- **账号不匹配、授权损坏或锁被占用**。先停任务，核实原操作系统用户与密钥、API ID、用户 ID、业务目录及其他进程。不会自动覆盖授权或重置绑定。确需重新授权时，先离线备份整个原授权目录及账本，确认没有待核实发送，使用原账号和原 API 进行交互授权。保留旧文件以便恢复。

## 功能边界与进度

| 功能 | v2 行为 |
|---|---|
| 频道、群、私聊、收藏夹 | 使用用户名、带符号的 Bot API 数字 ID 或 `me`。配置中的用户名首次解析后绑定数字 ID。未缓存的数字 ID 可能需要有限的对话扫描，必须有访问权限。 |
| 配置批量下载 | 起点 `last_read_message_id` 和终点 `end_message_id` 都包含在范围内。终点为 0 表示不设上限。`limit` 限制每次读取的历史条数，0 表示不限制。处理 459 后保存下一个起点 460。 |
| 下载恢复 | 普通配置任务每处理 100 条及退出时保存进度。先持久化失败和在途 ID，再写下一起点。历史有空洞时按实际消息 ID 推进。校验回执绑定账号、来源、媒体和路径。相同文件核验成功才跳过。 |
| 链接与命令 | 处理消息链接、`/get_info`、`/download` 和用户侧转发。Bot 只接受账号本人和显式允许的操作者私聊。非管理员不能借用用户身份操作私人聊天。Telegram 登录通知会话及向 Bot 转发受限制。 |
| 相册与评论 | 聚合相册并保留顺序。编号范围外的同话题成员可补充说明，跨话题成员不得提供说明。核对关联讨论及话题目标。受内容保护的消息不会转发或重新上传。 |
| 外发及监听 | `telegram_forward_mode` 支持 `copy` 和 `forward`。`upload_telegram_chat_id` 启用配置上传。`/listen_forward` 将规则、操作者、Bot、目标、模式和已处理位置存入 SQLite，重启先复查权限。普通有效规则按原位置恢复，论坛来源暂停待确认。显式停止监听才删除规则。 |
| 本地功能 | 文件命名、TXT、筛选、Web、云盘仍由 Python 管理。用户媒体支持照片、视频、文档、音频、语音和圆形视频。v2 不支持用户与 Bot 互相借用身份、会话或文件引用。 |

### 异常恢复与回滚

`sessions/user-v2.db` 记录账号与应用绑定、来源和目标标识、发送状态及回执。它还保存监听规则和配置名称绑定。不要删除此文件来解决启动报错。正常停止进程后再备份数据库、同名 WAL 文件和配置。原始凭证、数据库、私有配置和下载文件应留在本机。

```powershell
& $py -m tmd_grammers.reconcile .\sessions\user-v2.db
```

该命令只在本地列出未完成操作。`ready` 表示已确定未成功外发，可在下次显式任务中继续。`unknown` 表示需要人工核实，`rejected` 表示被明确拒绝。已提交但缺少回执的操作不会自动当成下载失败重发。核对实际目标后，可用 `--operation <操作标识> --confirmed <按原顺序排列的目标消息ID...>` 登记成功。只有确认所有成员都未发出时才使用 `--verified-absent`，部分回执或冲突证据会阻止重试。对账命令不会调用 Telegram。

从 3.0.0 退回前一版时，先停新任务、等待进程退出，确认 `client.lock`、`user-v2.db.lock` 已释放。保留现有检查点、下载成品、进度与最新账本。完成未决发送核对后，在独立环境恢复主仓库 `5c8551c`、引擎 `c8ebaf8`、已核验的 0.5.0 wheel 与配套旧配置。在原 Windows 账号下只运行一个实例，完成只读身份和状态检查再恢复任务。跨系统不能复制 DPAPI 文件或把加密密钥当作另一份授权。

## 发布候选的本地检查

见[构建、验证与发布条件](release-3.zh-CN.md)。旧版设计、性能记录和历史兼容路径只用于追溯。
