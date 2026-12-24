# Telegram Media Downloader 话题分类版

## 项目定位与上游基线

这是 Yuehen86 fork 的论坛群话题分类分支，基于上游仓库在提交 761c8b807a7192376633956288f63db4ec13b5cb 时的 master 源码。基础版本来自 [tangyoha/telegram_media_downloader](https://github.com/tangyoha/telegram_media_downloader)。本分支介绍的是 fork 中的源码改动，不代表上游官方版本，也不是上游发布的安装包。

Windows 便携版的内部标记为 3.0.2-topic.3。它是此 fork 使用的本地改版号，不是上游 GitHub Release 或新的官方版本号。

## 与原版的区别

| 项目 | 上游基线 | 话题分类分支 |
| --- | --- | --- |
| 论坛群文件夹 | 按现有频道名、日期和文件类型等目录规则保存，不会自动增加话题目录 | 可选在目录层级中增加话题层，一个群组任务按来源消息所属话题分类 |
| 话题文件夹命名 | 没有话题目录命名设置 | 支持话题名_编号、仅话题编号和仅话题名 |
| 文件筛选 | 沿用上游的消息、媒体和任务筛选 | 筛选规则保持不变，只有符合条件的消息才会创建并写入相应话题目录 |
| Web 设置 | 没有话题目录层级和命名预览 | 设置页增加话题层级选择、三种命名方式预览，支持中文、英文、俄文和乌克兰文 |
| 话题名称 | 原有通信引擎未提供本分支所需的话题标题查询 | 话题分类代码配合有标题查询能力的引擎，按 Telegram 话题名称建立文件夹 |
| 发布文件 | 以原项目的源码和官方发行方式为准 | 本分支包含源码、引擎补丁和 Windows x64 构建脚本，没有把 EXE、ZIP 或账号配置上传到仓库 |

## 在 Web 界面开启

1. 打开 **设置 → 目录与命名 → 目录层级**，选择 **添加话题名_编号**。例如将顺序设为 **频道名 → 话题名_编号 → 媒体类型**。这里的“频道名”是界面中的路径层名称，论坛群也会按其来源名称保存。
2. 也可以选择 **仅话题编号** 或 **仅话题名**。未添加话题层时使用原来的目录规则。
3. 在 **设置 → 下载与筛选** 确认下载保存目录和媒体类型。要保存纯文本消息时，开启 **保存消息文本**。
4. 在 **设置 → 频道任务** 添加一次整个论坛群。填写群组用户名或数字 ID。首次试用可用一段消息编号范围覆盖至少两个话题，起止消息编号均包含在内。
5. 保存更改并重启程序。完成下载后检查各话题目录。

例如使用群组名称、话题名_编号、媒体类型这三层目录时，结构类似下面的示意。媒体文件只会出现在实际有下载内容的话题中。

    下载目录/
    └─ 示例资源群/
       ├─ 软件分享_41/photo/
       └─ 使用教程_82/document/

## 实现方式与修改文件

下载器读取每条 Telegram 来源消息的 message_thread_id，按话题决定保存路径。消息筛选仍由原项目的任务处理流程执行。媒体和保存的纯文本都使用话题路径。没有符合条件的消息时不会只为该话题创建空目录。

| 代码范围 | 具体文件 | 修改内容 |
| --- | --- | --- |
| 下载路径与目录记忆 | media_downloader.py、module/topic_folders.py、module/app.py | 增加话题层路径生成，处理目录名清理、同名区分和重试后复用 |
| 消息与网页任务 | module/user_client.py、module/user_delivery.py、module/web_settings.py、module/web_transfers.py | 获取来源话题标识和标题，贯通 Web 设置、下载任务和文件保存 |
| 设置界面 | frontend/src/Settings.jsx、frontend/src/settingsModel.js、frontend/src/locales/、frontend/test-topic-folders.cjs、module/static/app/app.js | 添加话题目录选项、命名预览、四种语言文案和对应测试，并更新网页静态构建结果 |
| Telegram 标题引擎和打包 | tools/topic-engine.patch、tools/build_topic_windows.py | 在固定版本的通信引擎中加入论坛话题标题查询，并提供 Windows x64 便携包构建入口 |
| 自动化测试与 CI | tests/test_topic_folders.py、tests/test_download_progress.py、tests/test_web_portal.py、ci/first_run_smoke.py、ci/verify.py、ci/web_smoke.py | 覆盖筛选、并发、暂停、重试、重启、Web 设置和打包启动流程 |
| 示例与项目说明 | examples/config.full.example.yaml、.dockerignore、README.md、README_CN.md、本说明 | 更新配置示例和改版介绍 |

[完整分支文件和提交记录](https://github.com/Yuehen86/telegram_media_downloader/commits/codex/topic-folder-naming)。

## 命名和兼容性

- 默认不启用话题层。普通群、频道和已有目录设置继续按原规则工作。打开话题层后，重试、重启和话题改名都沿用该下载位置中首次确定的目录名称。
- 选择仅话题名时，如果同一群组内的话题重名，会自动加上编号。文件夹名会清理 Windows 不允许的字符。
- 读取 Telegram 话题标题需要配套引擎。构建脚本固定了通信引擎的源码提交，并应用 tools/topic-engine.patch 查询话题标题。Windows x64 版 3.0.2-topic.3 包含此配套引擎。
- 使用没有 topic 标题接口的原装 tmd-grammers 0.7.0 运行源码，或标题暂时不可读取时，话题名_编号和仅话题名模式会退回话题_编号。这个首次确定的回退名称也会保留。只需编号时可选择仅话题编号。
- 话题编号在所属群组内有意义。若在一个路径下保存多个重名群组，请给它们分别指定下载目录。
- 更改路径层级之前建议先处理完正在运行的任务。已经保存目标路径的 Web 任务可能需要重新添加。移除话题层不会搬动或删除已经下载的文件。
- Windows x64 便携版与原版分开保存配置和登录状态，首次使用改版需要在改版中单独登录 Telegram。此分支没有附带可直接下载的 EXE 或 ZIP。构建脚本当前只面向 Windows x64，未提供 Linux 或 macOS 的改版安装包。

## 验证记录

自动化检查结果为 325 项通过、1 项因 POSIX 文件锁条件跳过，另有 212 个子测试通过。Web 话题预览检查通过，覆盖三种命名方式、四种界面语言和关闭话题层的目录布局。前端构建通过。Windows 便携版还验证过启动、设置保存和重新启动后的读回。

已有有限的本机论坛群试用观察到 7 个有下载输出的话题目录。这个结果代表一次有限范围的实际试用，不能替代完整历史队列、长时间网络波动和所有 Telegram 群组配置的集成验证。

## 构建与许可

按照[上游源码运行说明](README_CN.md#源码运行)准备 Python 环境，然后准备 PyInstaller 6.22.3、Node.js 和 Rust MSVC 工具链。在 Windows x64 项目根目录执行下面的命令。输出目录需要为空。

    python tools/build_topic_windows.py --out dist/topic-rebuild

该命令重新构建前端与配套引擎，再生成经过检查的 Windows 便携包。本分支使用上游项目的 MIT 许可证，见 [LICENSE](LICENSE)。
