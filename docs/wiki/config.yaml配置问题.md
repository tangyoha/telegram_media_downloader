# config.yaml 配置问题 · 3.0.2

[最小配置](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.2/examples/config.example.yaml) · [完整配置参考](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.2/examples/config.full.example.yaml) · [进度模板](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.2/examples/data.example.yaml) · [历史版本](https://github.com/tangyoha/telegram_media_downloader/wiki/config.yaml配置问题/_history)

## Docker 启动前要准备什么

- [Docker 教程](https://github.com/tangyoha/telegram_media_downloader/wiki/Docker)中的快速安装只需保存 `docker-compose.yaml`。首次启动自动生成 `./settings/config.yaml`（下载规则、Web 设置和初始管理密码）与 `./settings/data.yaml`（重试记录）。
- 使用传统的单文件挂载时，需提前准备可写的 `config.yaml` 和 `data.yaml`。升级前请备份原文件并保留原来的挂载。
- 示例中的 `chat: []` 表示不自动读取频道历史。仅使用浏览器时可以保留空列表，快速安装已启用 Web，初始管理密码见 `web_login_secret`。Web 和 Bot 均关闭时，批量任务完成后程序会退出。
- 默认的 `save_path: ./downloads` 在容器内对应 `/app/downloads`。修改宿主机保存目录时，调整 Compose 的下载挂载。NAS 或 Windows 上的宿主机路径不能直接用作容器内的保存路径。
- [代理怎么填](https://github.com/tangyoha/telegram_media_downloader/wiki/Network#telegram-代理应该填什么) · [管理页 403 与端口问题](https://github.com/tangyoha/telegram_media_downloader/wiki/Network#遇到-403-怎么查) · [网盘上传设置](https://github.com/tangyoha/telegram_media_downloader/wiki/如何使用Rclone上传网盘)

## 如何限制 Bot 下载的文件大小

在 `config.yaml` 顶层添加以下选项，保存后重启。它只限制发给 Bot 的消息链接、`/download` 和直接发送或转发的附件，恰好 100 MB 的文件仍可下载。

```yaml
bot_download_filter: "file_size <= 100MB"
```

Bot 会同时检查能匹配到的频道 `download_filter` 和命令自带的条件。转发时如果隐藏了来源，就无法匹配频道规则，此时仍会检查 `bot_download_filter`。仅用 Bot 下载可以保留 `chat: []`。

## 如何只下载 TXT 文档

启用 `document` 后，在已有的 `file_formats` 中设置 `document: [txt]`。频道规则也可以使用 `download_filter: "file_extension == 'txt'"`。文件名后缀不区分大小写，无后缀的 `text/plain` 文档也会匹配。纯文字消息另用 `enable_download_txt: true`。

## 下载gif

旧教程建议添加 `animation`。**3.0.2 的 `media_types` 不接受这个值**，启动时会提示 `Unsupported media_types entry`。省略该字段会使用以下六种类型。

```yaml
media_types: [audio, photo, video, document, voice, video_note]
```

如果 GIF 是作为普通文件发送的，且 Telegram 将它识别为 `document`，可保留 `document` 类型。若同时设置了格式限制，确认它包含所需格式，或使用 `file_formats: {document: [all]}`。这不能让独立的 `animation` 类型变成文档。详见[发布版配置校验](https://github.com/tangyoha/telegram_media_downloader/blob/v3.0.2/module/config_yaml.py#L28-L79)。

## 修改配置后

终端编辑前先停机，避免程序保存进度时与手动编辑冲突。YAML 使用空格缩进，同一级键只写一次，布尔值使用不加引号的 `true` 和 `false`。如果通过 Web 修改设置，按页面的重启提示操作。升级时保留 `chat` 内的读取位置和 `data.yaml` 中的重试列表，参见[升级与备份](https://github.com/tangyoha/telegram_media_downloader/wiki/Upgrade-3.0#先做一份能还原的备份)。
