# Telegram Media Downloader 话题分类版

这个分支给 Telegram 论坛群添加了按话题保存的功能。一个群组只需要添加一个任务，程序会把通过筛选的消息按来源话题分到不同文件夹。目录默认采用 Telegram 里显示的**话题名称_编号**，例如 `软件分享_41`。话题层默认关闭，普通群和频道沿用原来的规则。

## 在 Web 界面开启

1. 打开 **设置 → 目录与命名 → 目录层级**，点 **添加话题名_编号**。例如把顺序排为 **频道名 → 话题名_编号 → 媒体类型**。界面会显示保存路径的预览，也可以选择 **仅话题编号** 或 **仅话题名**。
2. 到 **设置 → 下载与筛选**，确认保存目录和要下载的文件类型。需要保存纯文本时，开启 **保存消息文本**。
3. 到 **设置 → 频道任务**添加一次整个论坛群。填写群组用户名或数字 ID。试用时可以填写一段覆盖两个话题的起止消息 ID，范围包含首尾消息。
4. 保存更改并重新启动。下载后检查文件是否出现在各自的话题目录。

以“示例资源群”为例，使用上述三层目录会得到以下结构。

```text
下载目录/
└─ 示例资源群/
   ├─ 软件分享_41/photo/
   └─ 使用教程_82/document/
```

## 命名与兼容性

- 同一下载位置和命名方式下，重试、重启或 Telegram 话题改名后沿用首次确定的目录。选择仅话题名时，同一群内遇到重名会补上编号。两个同名群建议使用不同的保存位置。
- 话题标题需要配套引擎。本地构建的 Windows x64 便携版 `3.0.2-topic.3` 自带配套引擎，与官方版分开保存设置和登录状态，首次使用需要单独登录。这个分支提供源码和构建脚本。
- 使用原装 `tmd-grammers 0.7.0` 运行源码，或配套引擎无法取得标题时，名称模式会使用 `话题_编号`，并沿用这个目录。只需要编号时可直接选 **仅话题编号**。
- 要恢复原有目录规则，先处理完正在下载的任务，再移除话题层、保存并重启。已有文件会留在原位。

## 开发与构建

- 下载器根据消息的 `message_thread_id` 归类。目录层级在 `file_path_prefix` 中配置，三种话题命名方式分别使用 `topic`、`topic_id` 和 `topic_title`，同一层级列表中只能选一种。
- [目录分配和持久化](module/topic_folders.py)、[Web 设置](frontend/src/Settings.jsx)和[引擎补丁](tools/topic-engine.patch)分别处理保存路径、设置界面和话题标题查询。引擎使用已登录的 Telegram 会话查询论坛话题标题。
- 在 Windows x64 上按[上游源码安装说明](README_CN.md#源码运行)准备 Python 环境，然后安装 PyInstaller 6.22.3、Node.js 和 Rust MSVC 工具链。运行 `python tools/build_topic_windows.py --out dist/topic-rebuild` 可重建便携包，输出目录应为空。
- `python -m pytest -q tests/test_topic_folders.py tests/test_web_portal.py` 覆盖混合话题归类、筛选、设置和回退。`node frontend/test-topic-folders.cjs` 检查 Web 目录预览。测试使用合成数据，可离线运行。

基于 [Telegram Media Downloader](https://github.com/tangyoha/telegram_media_downloader)，沿用 [MIT 许可证](LICENSE)。
