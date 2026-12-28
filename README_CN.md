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

把 Telegram 消息链接粘贴到网页，就能将照片、视频和文件保存到本机。也可以批量下载频道历史、用自己的 Bot 接收任务，或将文件上传到网盘。

**[Windows](#windows) · [Docker](#docker) · [Linux 和 macOS](#linux-和-macos) · [源码](#源码运行) · [第一次下载](#第一次下载) · [升级到 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0) · [中文教程](https://github.com/tangyoha/telegram_media_downloader/wiki/Home)**

> [下载 3.0.2](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.2)（Windows、Linux、macOS）或[使用 Docker 部署](#docker)。全新安装首次启动会自动生成配置。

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

![下载任务队列和右侧文件详情](./screenshot/task-queue.png)

在任务列表里查看进度、暂停或继续下载。桌面端列表和详情可独立滚动，操作栏始终可见。界面跟随浏览器语言，也可在右上角切换中文、英文、俄文或乌克兰文。

## 快速开始

新安装只选一种方式，默认只允许本机访问。Windows 桌面版首次启动时可自行设置管理密码。命令行、Docker 和关闭自动打开浏览器的全新安装会生成 **8 位随机管理密码**。旧用户请先看[四平台升级指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0)，保留原来的配置、进度和授权。

### Windows

下载 [Windows x64 ZIP](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-windows-x64.zip)，校验后完整解压到可写目录，双击 **`tdl.exe`**，保持终端窗口开启。

- **3.0.3 开发版全新安装**：在自动打开的页面输入两遍管理密码（至少 8 个字符），点击「保存并继续」进入 Telegram 配置。请单独设置管理密码，避免使用 Telegram 两步验证密码。
- **中途关闭或链接失效**：首次设置链接有效期为 10 分钟。未完成设置时，关闭下载器并重新启动 `tdl.exe` 即可继续。若浏览器无法自动打开，可按终端显示的地址和配置文件路径，用临时密码解锁。解锁后可在设置中更改密码，重启生效。
- **3.0.2、已有配置或忘记密码**：原密码仍然有效。用记事本打开 `tdl.exe` 旁的 `config.yaml`（自定义目录以终端显示的路径为准），复制 `web_login_secret` 的值，不含两侧引号。请勿分享该文件。

[Windows 下载与校验](https://github.com/tangyoha/telegram_media_downloader/wiki/Windows) · [下一步，登录并下载](#第一次下载)

<details>
<summary>用 PowerShell 和 SHA256SUMS 校验 ZIP</summary>

将 [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/SHA256SUMS) 与 ZIP 放在同一目录，运行以下命令。校验通过后再解压。

```powershell
$zip = 'telegram-media-downloader-3.0.2-windows-x64.zip'
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$entry = @(Get-Content -LiteralPath .\SHA256SUMS | Where-Object { $_.EndsWith("  $zip") })
if ($entry.Count -eq 1 -and $entry[0] -eq "$hash  $zip") { 'SHA-256 OK' } else { throw 'SHA-256 mismatch' }
```

</details>

### Linux 和 macOS

独立包已内置 Python 和 Rust 引擎。选择下表中的安装包，同时下载 [SHA256SUMS](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/SHA256SUMS)。[查看架构和安装说明](https://github.com/tangyoha/telegram_media_downloader/wiki/Native-Packages)

| 系统 | x64（Intel 或 AMD） | ARM64 |
| --- | --- | --- |
| Linux，glibc 2.28 及以上 | [linux-x64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-linux-x64.tar.gz) | [linux-arm64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-linux-arm64.tar.gz) |
| macOS | [macos-x64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-macos-x64.tar.gz) | [macos-arm64.tar.gz](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-macos-arm64.tar.gz)（Apple Silicon） |

macOS 包未经 Apple Developer ID 签名或公证。将两个文件放在新建的可写目录，把 `archive` 改成实际文件名。

```sh
archive='telegram-media-downloader-3.0.2-linux-x64.tar.gz'
if command -v sha256sum >/dev/null; then
  sha256sum "$archive"
else
  shasum -a 256 "$archive"
fi
```

将结果和 `SHA256SUMS` 中对应文件名的哈希值比对。一致后再执行下面的命令，保留完整的 `tdl` 目录和符号链接。

```sh
tar -xzf "$archive" && cd tdl && ./tdl --check-runtime && ./tdl
```

打开终端显示的网址，在 `tdl/config.yaml` 查看 `web_login_secret`。[登录并下载](#第一次下载)

### Docker

新安装使用 Docker Compose v2。在**空目录**中将 [快速启动配置](https://raw.githubusercontent.com/tangyoha/telegram_media_downloader/v3.0.2/docker/quick.yaml) 另存为 `docker-compose.yaml`，再拉取 3.0.2 镜像。已有安装请先看[升级指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0#docker)。

```sh
docker compose pull
docker compose up -d --no-build
docker compose logs -f
```

打开日志里的地址，在 `settings/config.yaml` 查看 `web_login_secret`。按 Ctrl+C 可退出日志，容器继续运行。[Docker 详细教程](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker) · [群晖 NAS](https://github.com/tangyoha/telegram_media_downloader/wiki/使用群晖的docker安装-telegram_media_downloader)

### 源码运行

macOS 或 Linux 使用 Python 3.11–3.15。在源码目录执行，前两行只需在首次安装时运行。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python media_downloader.py
```

终端会显示管理页地址和密码所在的配置文件。优先使用 `http://127.0.0.1:5000/`，如端口已被占用，以首次启动显示的地址为准。[环境与依赖](https://github.com/tangyoha/telegram_media_downloader/wiki/Source)

<details>
<summary>让 AI 帮我安装</summary>

```text
请根据当前版本的 README 安装 https://github.com/tangyoha/telegram_media_downloader。
识别系统，保留已有配置、会话和下载进度。仅允许本机访问管理页。
启动后告诉我访问地址和本机查看密码的方法。由我自己登录 Telegram。
```

</details>

## 第一次下载

1. **解锁管理页**。刚设置好密码的用户可直接进行下一步。其他用户请打开启动时显示的地址，输入管理密码（`web_login_secret`）。
2. **登录 Telegram**。在设置里填入自己的 [API ID 和 API Hash](https://my.telegram.org/apps)。在手机 Telegram 的「设置 → 设备 → 连接桌面设备」扫码，或改用手机号登录。
3. **粘贴链接**。点击「新建任务」并选择下载。可以试试这条[公开文档消息](https://t.me/minios_news/354)。完成后在 `downloads/` 查看文件。

只下载单条消息时，保留 `chat: []` 即可。设置和授权会保存，重启后一般只需重新解锁网页。[查看完整操作步骤](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download)

### 下载过滤器与任务详情（v3.0.3）

在「新建任务」中选择单条消息或整个频道，点击「下载过滤器」套用常用模板或编辑条件。匹配预览使用示例文件。应用后只影响本次任务。要长期使用，请在设置里编辑频道或 Bot 的过滤器。整频道下载需要再次确认，重启后不会自动续扫，也不会改写配置频道的进度。

点击任务详情中的「已过滤」可按原因、文件名或消息 ID 查找记录，查看原文、导出 CSV，或选中最多 20 条消息单独下载。补下仍遵守全局媒体类型和格式限制。在详情中修改过滤器会预填一份新任务，确认后才开始。

启用 Web 管理页后，下载历史按账号保存在 `sessions/user-v2.db`。明细包含消息 ID、时间、话题、文件名、相对路径、大小、结果和过滤条件。开启 `hide_file_name` 后，新记录不保存文件名和相对路径，旧记录也会隐藏这些字段，并关闭归档浏览。原文按需从 Telegram 读取，已删除或无权访问的消息可能无法查看。任务最后更新 30 天后自动清理，也可以在「下载历史」中手动清除已结束任务的明细。清除记录不影响文件和下载进度。

v3.0.3 的引擎只把新的 `.sha256` 校验回执写入下载根目录的 `.tdl-meta/`，已有的 `.owner` 文件原样保留。备份时请保留这个隐藏目录，媒体旁的旧回执和未完成的下载也请保留在原处。旧引擎无法读取 `.tdl-meta/`。降级前请先停机，再把匹配的回执按原名复制回各自的媒体文件旁。

进度和没做完的消息保存在 `sessions/user-v2.db`。程序每读到一页消息，就先全部记下，处理完一条删掉一条。中途退出、下载失败或发送被拒的消息会留着，其他消息照常处理。一般失败在本次运行中会再试两次，监听则在后续轮询中继续重试。待核对的消息会留在清单里。过滤条件在处理时才判断，重试也按当前的条件。

`last_read_message_id` 是任务的起点，程序不会改写它。修改这个数字后，任务从新位置重新读取，之前没做完的消息仍会处理。`end_message_id` 之后的消息不处理，已经记下的会保留到范围放宽。手工转发和 Web、Bot 整频道下载各有自己的进度，不改动配置任务的进度，重启后也不会继续。Web 单条下载会在重启后恢复。发往同一目标的任务共用送达回执，已确认送达的不会再发。整频道任务会等文件下载完才结束。

相册会整组处理。已知成员在来源聊天里连续三次找不到，才会先处理能读到的成员。上传前有文件下载失败，整组留到下次重试，其他消息继续处理。监听会让频道末尾的相册多等一轮，大约一分钟。说明文字超长等明确的成员内容错误可以逐条重试。引擎暂忙、超时、限流或未说明具体原因的拒发都会保留整组。部分送达或结果不明的相册会暂停核对，已经确认的成员不会再发。

**什么情况下会暂停发送**　引擎在发送前把票据保存在用户授权目录，重启后先核对票据，再继续扫描。排队、编码、上传文件和发布前取消不计次。明确拒发或限流不增加次数，也不清除之前的次数。限流仍需等待冷却。引擎一旦记下即将发布，此时退出就可能留下不明结果，即使请求还没到 Telegram。

**第一次发送结果不明时，这条消息就会暂停，等待核对。** 即使单条消息的内容没有变化，它也可能已送达 Telegram。重启程序或换用同账号、同来源、同目标和同话题的任务，都不会自动重发这条消息。其他消息照常处理。如果连续两次发送都没拿到回执，剩余消息会等到下次轮询或运行时再处理。内容变化、相册部分送达、回执异常或旧记录无法判断时，也可能显示 `send_review`。请先核对目标聊天。

**上传到 Telegram 后始终保留本地文件。** 旧版的 `after_upload_telegram_delete: true` 会被忽略，启动时会显示警告。可以从 `config.yaml` 移除这一项。网盘上传的设置独立生效。

**核对暂停的消息**　先停机，同时备份 `sessions/`、引擎授权目录（通常是 `~/.telegram_media_downloader/default/`）和配对密钥。Docker 用户请保留 `/app/sessions`、`/state` 和 `/keys`。不要单独删除票据文件，也不要用旧数据库覆盖新回执。

用配套的 Python 环境执行下面的只读命令。独立版可把 `python -m module.recover_sends` 换成 `./tdl --recover-sends`，把 `python -m tmd_grammers.reconcile` 换成 `./tdl --reconcile-delivery`。Windows 使用 `./tdl.exe`。

```console
python -m module.recover_sends sessions/user-v2.db
```

- `active: true` 表示票据尚未结算。用原授权目录和数据库正常启动，让引擎核对。若仍未结算，请保留记录并排查原因。离线命令不能跳过这一步。
- `review: true` 表示需要人工核对。检查账号、来源、目标、话题和每个成员在目标端的结果。同一路由有多个 Bot 监听时，核对 `bot_id` 和 `owner_id`。请勿公开命令输出。
- **全部成员已送达**时，用 `python -m tmd_grammers.reconcile sessions/user-v2.db --operation OP --confirmed 5008 5009` 登记真实目标消息 ID。按照 `members` 的顺序逐个填写，单条只填一个，已确认的 ID 必须一致。重启后程序自动结清。已送达但没有操作号或状态仍为 `ready` 时，保留原记录。
- 只有确认**整组都没送达**，且没有冲突证据时，才把下面命令里的 `TASK` 和 `OP` 换成同一行的 `task` 和 `operation`。这一步只清零所选任务的次数，其他任务需分别核对。重启后只能按原内容和原成员重试。没有原文摘要的转发记录不能清零重试，仍可登记已核实的目标消息 ID。
- 旧版 `untracked` 记录只有计数，没有操作号和原随机号。即使停止监听，同一路线上的其他任务也会暂停这条消息。请分别核对清单中的各项任务。确认源消息 8 未送达后，可用 `--message 8` 替换 `--operation OP`。下次发送将用新随机号发送当前内容。核对操作不会重新启动已停止的监听。
- 部分送达、回执冲突、已拆分或结果仍不确定时，除非能核实全部成员已送达，否则保留记录。旧相册的 `reason` 为 `ready` 且成员计数不一致时，命令会拒绝清零。不要手工修改数据库。

```console
python -m module.recover_sends sessions/user-v2.db --task TASK --operation OP --verified-absent
```

要放弃某些消息，在 `config.yaml` 对应聊天条目下加上 `skip_message_ids: [消息ID, 消息ID]`。所有从这个聊天批量下载、转发和监听的任务，以及单条链接下载都会跳过它们，普通未完成记录也会清除。跳过消息不会授权重发待核对的内容，也不会抹掉旧版 `untracked` 计数。需要重新处理时，先从列表中移除，再把起点调回它之前。

每条配置按来源和目标分别记录进度。写上另一个目标就是一个新任务，从 `last_read_message_id` 开始，原任务没做完的消息不会发过去。停止监听会删除读取位置，重新添加后从最新消息开始。核对送达情况所需的记录仍会保留。

相册成员共用说明文字。下载时优先使用本条说明，其次是同一相册中最近的前一条，再往后找第一条。`caption` 和 `message_caption` 等效。为了在说明所在的消息读不到时仍能正确筛选，数据库会临时保存相册说明，处理完就删除，受保护内容的说明在转发时不保存。查询相册时看到的其他成员，只有在任务范围内才会处理。

把 `chat_id` 从用户名改成同一聊天的数字 ID，会接着原来的进度。消息受保护，或目标不接受这类消息时，监听试三次后停下，重启后再试。

从 v3.0.2 及更早版本升级时，每个聊天首次运行会从 `data.yaml` 导入一次 `ids_to_retry`，之后不再导入，也不再写入这个文件。想再次处理某些消息，可以随时在 `config.yaml` 对应聊天条目下写 `ids_to_retry: [消息ID]` 并重启。程序记下后会从文件中移除这一项，已经确认送达的消息不会重发。如果 `data.yaml` 损坏，还没运行过的聊天会停下，修复或删除它后即可继续。旧文件没有记录这些消息原本发往哪里，升级时请不要同时更换目标。升级和迁移前请备份 `config.yaml`、`data.yaml` 和 `sessions/user-v2.db`。

`caption` 按原始说明文字过滤，网址中的 `https://` 和换行会保留。生成文件名时仍会替换路径中的特殊字符。若旧规则匹配的是替换后的下划线，请改用原文。

使用 rclone 时，模拟运行不会算作上传成功。程序强制跳过同名目标，即使环境变量中设置了 `RCLONE_NO_CHECK_DEST`。开启上传后删除时，程序只在本次确实新传了一份并核对无误后删除原文件。远端已有同一文件时，原文件会保留。

### 话题选择与归档

在「新建任务」中选「整个频道」，输入开启话题的群组。点击「下载话题」可搜索名称或 ID、跨页多选。输入 `2026` 会同时查找名称含有该数字的话题和 ID 为 2026 的话题，输入 `#2026` 只查 ID。默认下载全部话题，选择后还可以在「下载过滤器」中添加文件类型、大小等条件。话题列表暂时不可用时可以手填 ID。单条消息根据原消息识别所属话题。

「按话题归档」默认关闭。Web 新建下载使用提交时确认的目录顺序和话题命名方式，修改默认值不会改变已有任务。可以只为本次任务开启，或在设置里调整目录层级与命名。以下配置会生成类似 `自然影像馆/风光摄影 (42)/2026_12/` 的目录。普通频道自动跳过话题层。

```yaml
file_path_prefix: [chat_title, topic, media_datetime]
topic_folder_format: title_id
```

- `title_id` 使用名称和 ID，`title` 仅使用名称，同名时追加 ID，`id` 使用 `Topic_42`。取不到名称时回退到 ID。
- 在 YAML 中可用 `date_format: "%Y/%m"` 按年、月分层。如果日期路径含盘符、根路径或 `..` 目录，程序会改用 `%Y_%m`，让文件留在下载目录中。
- 过滤掉的消息不占用目录名。首次下载确定的目录名按账号、群组、话题 ID 和命名方式保存在本地数据库。话题改名后复用原目录。切换命名方式或调整目录顺序不会搬动旧文件。
- 同一账号、同一群内，不同命名方式也会检查重名。如果旧记录中另一个话题已经占用 `Topic_42`，话题 42 按 ID 归档时会使用 `Topic_42 (42)` 等独立目录。如果旧记录已将不同话题映射到同一目录，下载会停止写入该冲突目录，可换一种命名方式重试。
- 在任务详情中点击话题可按结果查看消息。「归档目录」只显示本次任务已保存或确认存在的文件记录，不会扫描磁盘。过滤和失败明细中的预计路径不代表文件存在。清除历史不删除文件或目录映射。

## 使用指南

| 我想做什么 | 查看教程 |
| --- | --- |
| 下载一段频道历史，只保留指定文件 | [批量下载与过滤](https://github.com/tangyoha/telegram_media_downloader/wiki/Download-Guide) |
| 用手机发任务，转发或监听消息 | [Bot 设置与命令](https://github.com/tangyoha/telegram_media_downloader/wiki/Bot-Guide) |
| 修改保存位置、命名、队列或网盘 | [配置参考](https://github.com/tangyoha/telegram_media_downloader/wiki/Configuration) · [rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘) |
| 配置代理、远程访问或排查 403 | [网络与代理](https://github.com/tangyoha/telegram_media_downloader/wiki/Network) |
| 更新旧版、找回进度或恢复中断任务 | [升级到 3.0](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0) · [恢复与排错](https://github.com/tangyoha/telegram_media_downloader/wiki/Recovery) |

## 常见问题

**怎么让 Bot 跳过超过 100 MB 的文件？** 在 `config.yaml` 顶层设置 `bot_download_filter: "file_size <= 100MB"` 后重启。这个限制适用于发给 Bot 的消息链接、`/download` 和附件。能识别来源时，Bot 还会应用对应频道的 `download_filter`。命令末尾的条件可以进一步缩小范围。

**打不开管理页？** 核对启动输出的端口。容器里的 `127.0.0.1` 指容器本身。需要访问宿主机代理时请看[网络配置](https://github.com/tangyoha/telegram_media_downloader/wiki/Network)。

**升级后又要扫码？** 2.x 的个人账号授权需要重新登录一次。3.x 重建后若再次要求登录，先检查原用户、授权目录和密钥。[按平台检查](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0)

## 贡献

欢迎[报告问题](https://github.com/tangyoha/telegram_media_downloader/issues)或提交代码。开发与测试步骤见[贡献指南](./.github/CONTRIBUTING.md)和[行为准则](./.github/CODE_OF_CONDUCT.md)。

## 赞助

[PayPal](https://paypal.me/tangyoha?country.x=C2&locale.x=zh_XC)

<p>
<img alt="支付宝" style="width:30%" src="./screenshot/alipay.JPG">
<img alt="微信支付" style="width:30%" src="./screenshot/wechat.JPG">
</p>

## Star 趋势图

[![GitHub Star 趋势图](https://api.star-history.com/svg?repos=tangyoha/telegram_media_downloader&type=Date)](https://star-history.com/#tangyoha/telegram_media_downloader&Date)
