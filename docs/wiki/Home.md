# Telegram Media Downloader Wiki

**3.0.0** · [发行说明 / Release](https://github.com/tangyoha/telegram_media_downloader/releases/tag/v3.0.0) · [中文说明](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md) · [English README](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md)

## 安装与配置 · Installation

| 场景 | 中文 | English |
| --- | --- | --- |
| Docker Compose | [拉取镜像、登录和升级](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker) | [Docker setup and upgrades](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English) |
| 群晖 NAS | [群晖部署](https://github.com/tangyoha/telegram_media_downloader/wiki/使用群晖的docker安装-telegram_media_downloader) | [Docker host networking](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English#1-check-the-host) |
| Windows x64 | [免安装包](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#windows) | [Windows bundle](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#windows) |
| 源码运行 | [源码运行](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#源码运行) | [Run from source](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#from-source) |
| YAML | [配置问题](https://github.com/tangyoha/telegram_media_downloader/wiki/config.yaml配置问题) | [Configuration reference](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/examples/config.full.example.yaml) |

新用户可通过 Web 扫码或手机号登录。已有安装请保留配置、进度、授权目录、密钥和会话。Docker 3.0.0 使用 Host 网络。升级前请阅读[备份说明](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker#升级与备份)。

For a new installation, sign in from the web app by QR code or phone. The 3.0.0 Compose setup uses host networking. [Back up the original files and volumes before upgrading](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker-English#backups-and-upgrades).

## 使用指南 · Guides

| 功能 | 中文 | English |
| --- | --- | --- |
| 批量下载 | [频道与消息范围](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#批量下载) | [Batch downloads](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#batch-downloads) |
| 过滤器 | [如何使用过滤器](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用过滤器) | [How to use filters](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-use-Filter) |
| Bot | [如何使用机器人下载](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用机器人下载) | [How to download using a Bot](https://github.com/tangyoha/telegram_media_downloader/wiki/How-to-Download-Using-Robots) |
| 网盘上传 | [配置 rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘) | [Rclone uploads](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone) |

[旧版 Windows 教程](https://github.com/tangyoha/telegram_media_downloader/wiki/window-简单安装使用)和[旧版中文教程](https://github.com/tangyoha/telegram_media_downloader/wiki/中文教程)可供历史版本查阅。早期 Bot 和过滤器示例请与 [3.0.0 说明](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README_CN.md#bot)对照使用。

Use the versioned README for current Windows and source installation instructions. Check older Bot and filter examples against the [3.0.0 documentation](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.0/README.md#bot).
