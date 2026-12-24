# Telegram Media Downloader topic-folder fork

## Project scope and upstream baseline

This branch adds forum-topic folder classification to the Yuehen86 fork. It is based on the upstream repository's master tree at commit 761c8b807a7192376633956288f63db4ec13b5cb of [tangyoha/telegram_media_downloader](https://github.com/tangyoha/telegram_media_downloader). This page describes source changes in the fork. It does not represent an upstream release or an official installer.

The Windows portable build uses the local edition label 3.0.2-topic.3. This is the fork's build label, not an upstream GitHub Release or official version number.

## How this branch differs from upstream

| Area | Upstream baseline | Topic-folder branch |
| --- | --- | --- |
| Forum-group folders | Uses the existing chat-name, date and media-type layout. It does not add a folder for each topic automatically. | Adds an optional topic layer. One group task routes each source message according to its forum topic. |
| Topic naming | Has no topic-folder naming control. | Offers topic name and ID, topic ID only, or topic name only. |
| Message filtering | Uses the upstream message, media and task filters. | Preserves those filters. Only messages accepted by the existing rules create and write to a topic folder. |
| Web settings | Has no topic-layer control or topic-path preview. | Adds a topic layer and naming preview in Chinese, English, Russian and Ukrainian. |
| Topic titles | The baseline engine does not expose the title lookup needed by this feature. | The folder code works with a paired engine that can query Telegram forum topic titles. |
| Distribution | Follows the upstream source and release process. | This branch contains source, an engine patch and a Windows x64 build script. It does not include an EXE, ZIP or account configuration. |

## Enable the feature in the Web UI

1. Open **Settings → Folders & filenames → Folder structure** and choose **Add topic name_ID**. For example, arrange the layers as **Channel name → Topic name_ID → Media type**. “Channel name” is the existing UI label for the source-name layer. It also applies to forum groups.
2. You can choose **Topic ID only** or **Topic name only** instead. If no topic layer is added, the original path layout remains in effect.
3. Under **Settings → Downloads & filters**, check the download folder and enabled media types. Turn on **Save message text** if plain text should also be saved.
4. Under **Settings → Channel tasks**, add the whole forum group once. Enter its username or numeric ID. For a first trial, choose a message range spanning at least two topics. Both end messages are included.
5. Save the settings and restart the program. Inspect the resulting topic folders after download.

With source name, topic name_ID and media type layers, the result looks like this. A topic folder appears only when it receives download output.

    Download folder/
    └─ Sample group/
       ├─ Software sharing_41/photo/
       └─ Tutorials_82/document/

## Implementation and changed files

The downloader reads each source message's Telegram message_thread_id and uses it to select the save path. Existing task filters continue to decide which messages are downloaded. Saved media and plain-text messages use the topic path. A topic with no qualifying messages does not get an empty folder.

| Code area | Files | Changes |
| --- | --- | --- |
| Download paths and directory records | media_downloader.py, module/topic_folders.py, module/app.py | Adds topic-aware path construction, safe folder-name cleanup, duplicate-name handling and reuse across retries |
| Messages and Web tasks | module/user_client.py, module/user_delivery.py, module/web_settings.py, module/web_transfers.py | Gets the source topic ID and title, then carries the setting through Web tasks and file saving |
| Settings interface | frontend/src/Settings.jsx, frontend/src/settingsModel.js, frontend/src/locales/, frontend/test-topic-folders.cjs, module/static/app/app.js | Adds topic folder controls, path previews, four locale entries and tests, then updates the built Web assets |
| Telegram title engine and packaging | tools/topic-engine.patch, tools/build_topic_windows.py | Adds a forum-topic title query to a pinned engine version and provides a Windows x64 portable build entry point |
| Automated tests and CI | tests/test_topic_folders.py, tests/test_download_progress.py, tests/test_web_portal.py, ci/first_run_smoke.py, ci/verify.py, ci/web_smoke.py | Covers filtering, concurrency, pause, retry, restart, Web settings and first-run packaging |
| Examples and project docs | examples/config.full.example.yaml, .dockerignore, README.md, README_CN.md and this guide | Updates the example configuration and fork documentation |

See the [branch commit history and complete changed-file lists](https://github.com/Yuehen86/telegram_media_downloader/commits/codex/topic-folder-naming).

## Naming and compatibility

- The topic layer is disabled by default. Regular groups, channels and existing folder settings keep their original layout. Once a topic directory is chosen for a download location, retries, restarts and later topic renames reuse that first directory name.
- In topic-name-only mode, duplicate names within one group get an ID suffix. Windows-invalid filename characters are cleaned up.
- Reading a Telegram topic title needs the paired engine. The build script pins the engine source commit and applies tools/topic-engine.patch to query topic titles. The Windows x64 3.0.2-topic.3 build includes this engine.
- When source code uses the unpatched tmd-grammers 0.7.0 engine, or a title cannot be read, topic name and ID mode and topic-name-only mode fall back to a folder named in Chinese with the literal prefix 话题 and the numeric ID. For example, topic 41 falls back to 话题_41. This first fallback name is also reused. Choose topic ID only when the ID alone is sufficient.
- A topic ID is meaningful within its own group. Give same-named groups separate download folders if they share one output root.
- Finish active downloads before changing the folder layout. Existing Web tasks with a saved output path may need to be recreated. Removing the topic layer leaves downloaded files in place.
- The Windows x64 portable build keeps configuration and login state separate from the upstream build. Sign in to Telegram separately in this edition on first use. No ready-to-download EXE or ZIP is included in this branch. The build script currently targets Windows x64 only. There is no Linux or macOS edition package here.

## Verification status

Automated Python checks report 325 passed, 1 skipped for a POSIX file-lock condition, and 212 passing subtests. The Web topic-preview check passed for all three naming modes, all four interface languages and the flat layout with topic folders disabled. The frontend build passed. Windows portable-edition checks covered startup, saving the setting and reading it back after restart.

A limited local trial in a real forum group observed downloaded output in seven topic folders. This is evidence from one bounded trial, not full-history queue validation, sustained network testing or end-to-end coverage of every Telegram group setup.

## Build and license

Follow the [upstream source instructions](README.md#from-source) to prepare Python, then install PyInstaller 6.22.3, Node.js and the Rust MSVC toolchain. On Windows x64, run this command from the repository root. Use an empty output directory.

    python tools/build_topic_windows.py --out dist/topic-rebuild

The command rebuilds the Web assets and paired engine before producing a checked Windows portable package. This fork uses the upstream MIT license in [LICENSE](LICENSE).
