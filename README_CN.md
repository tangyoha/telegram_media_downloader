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

> **话题分类改版 / Topic folders.** 一个论坛群只需添加一次任务，程序会按话题名和编号分类保存通过筛选的消息。下面是原版与分支的主要差异。[中文项目说明](./README_TOPIC.md)和[English project guide](./README_TOPIC_EN.md)中列出了完整的操作和代码细节。

## 本分支的话题分类改动

本分支以 [上游 master 提交 761c8b8](https://github.com/tangyoha/telegram_media_downloader/commit/761c8b807a7192376633956288f63db4ec13b5cb) 为基线。上游按已有目录规则保存文件，本分支增加了可选的话题目录层，用于分类保存 Telegram 论坛群消息。

| 项目 | 上游 master | 话题分类分支 |
| --- | --- | --- |
| 目录分配 | 按已配置的来源、日期和媒体类型层保存 | 根据每条来源消息的话题编号增加话题文件夹 |
| 下载筛选 | 使用原有筛选规则 | 保留筛选规则，只给符合下载条件的消息分配话题路径 |
| Web 设置 | 没有话题目录选项 | 新增话题名_编号、仅编号、仅名称三种方式和目录预览，支持四种界面语言 |
| 话题标题 | 原版引擎没有本功能所需的标题查询接口 | 增加配套引擎补丁，取不到标题时保留编号回退目录 |

改动范围包括下载和目录记忆、设置界面和四种语言文案、构建后的网页资源、Telegram 话题标题引擎补丁、Windows x64 构建脚本及回归测试。主要文件有 media_downloader.py、module/topic_folders.py、module/user_client.py、frontend/src/Settings.jsx、frontend/src/settingsModel.js、frontend/src/locales/、module/static/app/app.js、tools/topic-engine.patch、tools/build_topic_windows.py 和 tests/test_topic_folders.py。

**验证结果**为 325 项 Python 测试通过、1 项因平台文件锁条件跳过，另有 212 个子测试通过。三种话题命名预览和四种界面语言的检查通过。有限的 Windows 论坛群试用中，已观察到 7 个有下载输出的话题目录。

**构建范围**为 Windows x64。分支里有源码和构建脚本，不含可下载的便携版 ZIP 或 EXE。3.0.2-topic.3 是本地改版标记，不是上游发布版本。

查看[中文实现说明](./README_TOPIC.md)或[English implementation guide](./README_TOPIC_EN.md)，了解操作步骤、代码文件、兼容条件和测试细节。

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
