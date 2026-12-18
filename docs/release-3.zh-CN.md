# 3.0.0 候选构建与发布条件

主程序固定 `tmd-grammers==0.6.0` 和 IPC v2。默认配置与 Bot 都通过同一个 Rust 用户进程工作。引擎 wheel 和原生程序由独立引擎仓库构建，主项目交付 Windows 免安装包和 Linux 多架构容器。以下命令用于离线功能检查，构建工具和依赖需要联网获取。

Linux 和 macOS 请将下载目录、凭证目录和单独挂载的密钥目录分开。保留默认配置时，本地密钥可以放在凭证目录内。不要让下载目录包含密钥目录，也不要把下载目录设为密钥目录的子目录。凭证目录使用 `0700`，私有文件使用 `0600`。遇到权限错误时请核对所有者和权限，保留现有冷却记录。

Bot 直收的附件会先写进独立临时目录。同名文件已存在时不会覆盖。跨卷移动时，目标卷需要留出完整文件所需的空间。Unix 目标卷需支持硬链接。

## 本地复现

使用独立的干净检出和 CPython 3.12。将引擎 CI 生成、已核验 SHA256SUMS 的 wheel 放在 `wheelhouse/`。不要将正式授权、下载、用户配置或日志复制到工作目录。

```console
python -m pip install uv==0.13.17
python ci/verify.py test --wheelhouse wheelhouse
```

每个 CPython 版本使用独立环境，默认覆盖 3.11 至 3.15。候选模式禁用引擎安装缓存，并按实际选择的 wheel 校验已安装程序的 SHA-256，防止同版本旧构建混入。重复本地安装时使用新的虚拟环境和本次构建的 wheel。脚本校验版本和依赖后，使用隔离副本、模板和临时状态目录，启动真实 Rust 二进制完成离线握手，然后运行 pytest。3.12 还构建应用 wheel 并从源码目录之外运行安装后的入口。`--versions 3.12` 仅用于定位失败。正式 wheel 上架后可省略 `--wheelhouse`。不要用生产目录直接运行测试套件。

在 Windows x64 上执行以下命令。产物在 `dist/`，包含解压版 ZIP 与 SHA256SUMS。脚本解压后核对内置 Rust 程序与安装目录中的程序是否一致，再运行 `tdl.exe --check-runtime`，检查离线握手和重开凭证。

```powershell
python ci/verify.py windows --wheelhouse wheelhouse
```

在具备原生支持或已配置仿真的 Linux Buildx 环境中逐个处理目标架构。以下命令仅加载本机镜像。CI 为两种架构分别指定原生 Linux 运行器。使用其他架构的本机复现时须标明仿真。

```bash
set -euo pipefail
for arch in amd64 arm64; do
  docker buildx build --load --platform "linux/$arch" \
    --build-arg TMD_WHEEL_SOURCE=candidate -t "tmd-tested:$arch" .
  python ci/docker_smoke.py --arch "$arch" --image "tmd-tested:$arch" --wheelhouse wheelhouse
done
```

`.dockerignore` 按文件逐项放行。新增运行文件或升级 wheel 时一并核对允许清单。`candidate` 模式缺包即失败。默认模式依赖 PyPI 的精确版本。传入 `--wheelhouse` 时，脚本会核对镜像内程序与同架构候选 wheel 的 SHA-256。镜像通过运行时挂载读取配置。测试只在随机测试目录和一次性卷中工作，关闭容器网络，用合成凭证和本地 rclone 文件夹检查以下行为。

- 镜像架构、内容清单、模板、握手、Unicode 路径、越界拒绝、卷权限与重启复用。
- Compose 保留实际服务挂载，用隔离配置覆盖测试镜像和网络。写入并重新读取配置游标和失败 ID。
- 模拟密钥权限错误、篡改和缺失，确认不会自动覆盖已有凭证或重新发放密钥。
- 模拟本地网盘上传。默认保留源文件，只有显式布尔值 `after_upload_file_delete: true` 才请求成功后删除。rclone 要求成功退出和传输记录。遇到同名文件先比较长度和远端 SHA-256 或 SHA-1，无法核实就保留本地文件并报告失败。压缩使用临时目录。若使用 Aligo，需另装此可选依赖并单独验收，测试不会访问真实网盘。

## 远端预检

普通提交、PR 和手工 CI 都没有发布 job。`Application CI` 默认安装已发布引擎，预发联调使用默认分支上的手工触发，同时指定 `engine_run_id` 和审核过的完整 `engine_commit`。它校验来源仓库、工作流路径、事件、结果及 SHA。若引擎是私有仓库，需为手动任务配置限该仓库 Actions 只读的 `ENGINE_ACTIONS_READ`，PR 不读取此凭据。

发布前可在一个私有临时仓库进行合并预检。不上传历史、运行配置、密钥、会话、业务数据、日志或发布工作流。校验三份源码的来源与底层 tree，重新建立临时 gitlink。每个原生任务直接使用当次构建的 wheel 验证主项目。私有 CI 仅在已核实免费额度时启动。不得把本机 act、QEMU 或交叉检查计入 GitHub 原生成功项。

## 正式发布须另行确认

两个仓库的日常 CI 产物保留 1 天。版本标签流水线中用于审核的最终产物保留 7 天，仍受仓库策略约束。请在有效期内完成审批。引擎在归集时执行 `twine check --strict`，上传前再次核验同次构建的五个 wheel 和原生 ZIP。如已过期，先核对已发布的版本和哈希，禁止从其他运行补入同名文件。

1. 提交代码和审核记录，核实五种原生平台、两个 Docker 架构、Windows 解压运行结果、测试跳过原因及 SHA256SUMS。确认仓库部署名、发布标签保护规则和各 environment 的人工审批已实际生效。没有确认之前禁止创建标签或发行物、发布 PyPI 或推送镜像。
2. 经授权后先发布引擎。`tangyoha/tmd-grammers` 的受保护标签须与引擎元数据对应，使用 PyPI Trusted Publishing，随后发布 GitHub 资产。确认五个 wheel 可安装再验证主程序默认路径。
3. 主仓库的 `publish.yml` 只接受 `tangyoha/telegram_media_downloader` 上受保护的版本标签。要求手输匹配标签和完整 `reviewed_commit`，验证标签指向以及提交属于默认分支。发布任务使用 `dockerhub` 和 `release` 两个审批环境。仅在 `dockerhub` 审批通过后的登录步骤引用原有 `DOCKER_HUB_USERNAME` 和 `DOCKER_HUB_ACCESS_TOKEN`。账号须有目标仓库的推送权限。构建步骤不接收这两项凭证。
4. 主程序复用同次验证过的两个镜像和 Windows ZIP。Docker Hub 默认只更新版本标签，`update_latest` 默认关闭，显式选择时只允许默认分支当前提交。所有步骤按需授权。若平台不认可标签保护，先修复实际仓库规则，禁止绕过校验。
5. 中途失败先核对已存在的版本、平台清单和校验值。不要覆盖已发布的内容、重建同名 wheel 或盲目重发。运行环境回退按 [IPC v2](ipc-v2.zh-CN.md#异常恢复与回滚) 执行，保留当前业务账本。

### 从旧发布流程切换

原有两项 Docker 凭证属于仓库级 Secret。部署环境审批只控制使用该环境的任务。正式切换前，确认默认分支已经删除 `docker-publish.yml`、`docker-publish-release.yaml`，不在旧提交上打标签。检查当前可写分支和其他工作流的凭证引用。后续轮换时，可将最小权限凭证放在同名的 `dockerhub` 环境中，验证后再退役仓库级旧凭证。

首次 PyPI 上传之前，可在单独的预检分支按审核过的公开 Git 提交构建本机架构的 wheel。预检提交不能合并到默认分支。正式发布以 PyPI 的固定版本重新执行完整构建和测试。
