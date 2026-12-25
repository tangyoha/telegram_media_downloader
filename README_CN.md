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

新安装只选一种方式。程序会生成配置和一个 **8 位随机管理密码**，默认只允许本机访问。旧用户请先看[四平台升级指南](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0)，保留原来的配置、进度和授权。

### Windows

下载 [Windows x64 ZIP](https://github.com/tangyoha/telegram_media_downloader/releases/download/v3.0.2/telegram-media-downloader-3.0.2-windows-x64.zip)，校验后完整解压到可写目录，双击 **`tdl.exe`**。保留终端窗口，浏览器会自动打开。管理密码在同目录的 `config.yaml` 中，找到 `web_login_secret` 即可。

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

1. **解锁管理页**。打开启动时显示的地址，输入 `web_login_secret` 的值。它只用于本地管理，和 Telegram 两步验证密码分开。
2. **登录 Telegram**。在设置里填入自己的 [API ID 和 API Hash](https://my.telegram.org/apps)。在手机 Telegram 的「设置 → 设备 → 连接桌面设备」扫码，或改用手机号登录。
3. **粘贴链接**。点击「新建任务」并选择下载。可以试试这条[公开文档消息](https://t.me/minios_news/354)。完成后在 `downloads/` 查看文件。

只下载单条消息时，保留 `chat: []` 即可。设置和授权会保存，重启后一般只需重新解锁网页。[查看完整操作步骤](https://github.com/tangyoha/telegram_media_downloader/wiki/First-Download)

### 下载过滤器与任务详情（v3.0.3）

在「新建任务」中选择单条消息或整个频道，点击「下载过滤器」套用常用模板或编辑条件。匹配预览使用示例文件。应用后只影响本次任务。要长期使用，请在设置里编辑频道或 Bot 的过滤器。整频道下载需要再次确认，重启后不会自动续扫，也不会改写配置频道的进度。

点击任务详情中的「已过滤」可按原因、文件名或消息 ID 查找记录，查看原文、导出 CSV，或选中最多 20 条消息单独下载。补下仍遵守全局媒体类型和格式限制。在详情中修改过滤器会预填一份新任务，确认后才开始。

启用 Web 管理页后，下载历史按账号保存在 `sessions/user-v2.db`。明细包含消息 ID、时间、话题、文件名、相对路径、大小、结果和过滤条件。开启 `hide_file_name` 后，新记录不保存文件名和相对路径，旧记录也会隐藏这些字段，并关闭归档浏览。原文按需从 Telegram 读取，已删除或无权访问的消息可能无法查看。任务最后更新 30 天后自动清理，也可以在「下载历史」中手动清除已结束任务的明细。清除记录不影响文件和下载进度。

配置任务遇到暂时读不到的消息，会把它列为「待重试」，继续扫描后面的消息。下一次运行同一配置时会重新读取并应用过滤条件。扫描中途停止或出错时，已经读到但还没处理的消息会按账号、来源和目标记在 `sessions/user-v2.db`，下次一并处理。手动调高起点，或更换来源、目标后，这类还没开始处理的记录会被放弃。已列为待重试的消息不受起点影响。纯下载可在下载历史中查看每次运行的待重试数量，配置转发在当次任务队列中显示。手工创建的 Web 和 Bot 任务不会改动配置待办。

手工转发时，Web 和 Bot 会核对指定范围内的相册成员。发现缺失时会列出消息 ID 并在发送该组前停止。已经发出的其他消息会保留，补齐后可手工重试。只选其中一张时，不要求范围外的成员也可读。

转发相册时，程序只发送实际读到并通过筛选的消息。发现范围内缺少成员，会等相册补齐。配置转发可继续处理其他消息，Web 和 Bot 监听会停在这组消息之前，后续轮询时重试。如果相册的一部分已经确认送达，后来又出现其余成员，配置转发和监听只补发剩下的，不会重复发送。某组消息的发送结果无法确认时，配置转发会继续处理其他消息，这组不列入待重试，也不会自动重发。任务会一直显示错误，直到核对目标频道并确认结果。连续两组都无法确认时，本次任务会停止。待重试的消息、相册成员和扫描进度统一保存在 `sessions/user-v2.db`，`data.yaml` 是同步导出的副本，手动增删其中的 `ids_to_retry` 仍然有效，只改这一项即可。被过滤掉或从列表中删去的相册成员，不会因为后来放宽条件或相册出现新成员而再次转发。需要重新处理时，请把起点调回它之前。迁移或备份实例时请一并保留这两个文件和 `config.yaml`。

配置下载依赖相册说明时，程序会在同一数据库记录说明来源和关联消息的 ID，不保存说明原文。如果来源暂时不可读，受影响的文件会等待重试。来源恢复后，程序会根据最新说明重新筛选。

`end_message_id` 同时限制新消息和旧重试。调小结束 ID 后，超出范围的待办仍会保留，恢复范围后再处理。转发相册时会等待已知成员到齐。只有实际读到对应消息并核对来源和相册后才会处理，完成后自动清除。仅下载时，过滤器和文件名优先使用本条说明，缺少说明时先找同一话题、同一相册中最近的前一条说明，再找后面的第一条说明。`caption` 和 `message_caption` 等效。只为读取说明而查到的消息不会自动加入下载。

新产生的重试会在 `data.yaml` 的 `retry_route` 中记录来源和目标的数字 ID，仅下载时目标为空。相册重试还会保留相册 ID，即使某次只读到一个成员。更换来源、改发其他群或改为仅下载会暂停这条配置，恢复原来的来源和目标即可继续。旧版只有 `ids_to_retry` 的普通列表沿用当前配置。旧版有 `retry_albums` 却没有绑定信息时，先停机并备份 `data.yaml`，确认原来的两个 ID 后，在对应聊天条目下补上 `retry_route: [来源数字ID, 目标数字ID]`。无法确认时请保持暂停。旧相册全部成员均不可读时，程序会暂缓转发新发现的相册，直到可以识别旧相册。单独的消息仍可正常处理。

`caption` 按原始说明文字过滤，网址中的 `https://` 和换行会保留。生成文件名时仍会替换路径中的特殊字符。若旧规则匹配的是替换后的下划线，请改用原文。

使用 rclone 时，模拟运行不会算作上传成功。程序强制跳过同名目标，即使环境变量中设置了 `RCLONE_NO_CHECK_DEST`。请勿在配置文件与环境变量中为同一远端指定不同的后端类型。开启上传后删除时，若目标指向源文件，或无法确认独立副本，程序会保留原文件并报告上传失败。

### 话题选择与归档

在「新建任务」中选「整个频道」，输入开启话题的群组。点击「下载话题」可搜索名称或 ID、跨页多选。输入 `2026` 会同时查找名称含有该数字的话题和 ID 为 2026 的话题，输入 `#2026` 只查 ID。默认下载全部话题，选择后还可以在「下载过滤器」中添加文件类型、大小等条件。话题列表暂时不可用时可以手填 ID。单条消息根据原消息识别所属话题。

「按话题归档」默认关闭。Web 新建下载使用提交时确认的目录顺序和话题命名方式，修改默认值不会改变已有任务。可以只为本次任务开启，或在设置里调整目录层级与命名。以下配置会生成类似 `自然影像馆/风光摄影 (42)/2026_12/` 的目录。普通频道自动跳过话题层。

```yaml
file_path_prefix: [chat_title, topic, media_datetime]
topic_folder_format: title_id
```

- `title_id` 使用名称和 ID，`title` 仅使用名称，同名时追加 ID，`id` 使用 `Topic_42`。取不到名称时回退到 ID。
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
