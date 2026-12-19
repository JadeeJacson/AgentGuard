# 05 · Windows 上的第一次容器练习

[路线图](README.md) · M10 容器执行器、M08 生命周期

先想一个小任务。订单有两笔，金额为 7 和 11。程序只需返回 18。为了完成这次计算，它需要你的桌面文件、模型密钥、网络、Git 仓库，或者修改报告的权限吗？都不需要。**先列出完成任务所需的最少输入，再决定容器能接触什么。**

## 1. 五个词和两条边界

| 名称 | 大白话解释 | 这次练习 |
|---|---|---|
| 宿主机 | 运行 Docker 相关服务的环境 | 你从 Windows 的 PowerShell 发出命令，Docker Desktop 管理 Linux 容器环境 |
| 镜像 image | 创建容器时使用的文件和程序模板 | 已准备好的 Python Linux 镜像 |
| 容器 container | 按模板和运行参数创建的一次运行实例 | 只执行预先写好的计算和检查程序 |
| 挂载 mount | 让容器在某个位置看到额外的存储 | 只额外申请一个有限大小的临时工作区，不挂载主机项目目录 |
| 执行器 runner | 网关中负责配置、启动、限时、取回和清理任务的代码 | [docker_probe.py](examples/docker_probe.py) 展示其中的最小路径 |

**权限边界**决定某个调用者能否对这份订单做汇总。**运行边界**决定获准的程序实际能读取什么、写到哪里、能运行多久。即使网关判断正确，给程序挂上整台电脑的文件也会扩大它的实际能力。

普通临时目录便于还原文件初态，程序仍然拥有其进程身份的其他权限。Docker 可以约束文件视图、网络和资源，容器使用所在 Linux 环境的内核。首版限定为可信固定作业，不作任意程序或多租户强隔离承诺。

## 2. 第一次准备环境

先在仓库根目录运行预览。无需 Docker，不会下载镜像、创建容器或执行计算。

```powershell
python --version
python docs/plan/examples/docker_probe.py
```

若看到 `PREVIEW ONLY` 和一组参数，说明脚本能正常构造命令。接着确认你在自己的开发机上使用本地 Docker Desktop 环境。

1. 在 PowerShell 中检查 WSL。若系统尚未安装 WSL，可按微软说明在管理员 PowerShell 运行 `wsl --install` 并按提示重启。已安装时按需运行 `wsl --update`。
2. 按 [Docker Desktop 的 Windows 安装说明](https://docs.docker.com/desktop/setup/install/windows-install/) 检查系统版本、虚拟化和 WSL 要求，安装并启动 Docker Desktop。此练习使用 WSL 2 后端与 Linux 容器。
3. 在普通 PowerShell 中运行以下检查。`docker version` 应能看到客户端和服务端。`docker info` 的操作系统类型应为 `linux`。检查当前上下文是否指向你准备做练习的本地引擎。

```powershell
wsl --version
wsl --status
docker context show
docker version
docker info --format '{{.OSType}}'
```

如果命令不存在，先完成安装并重新打开终端。如果只有客户端信息，先确认 Docker Desktop 已启动。若返回 `windows`，在 Docker Desktop 切换到 Linux 容器再试。[微软 WSL 安装指南](https://learn.microsoft.com/en-us/windows/wsl/install) · [Docker WSL 2 后端](https://docs.docker.com/desktop/features/wsl/)

## 3. 第一次真正启动任务

环境准备好后运行下面两条命令。第一条从镜像仓库获取镜像，会使用网络和磁盘。第二条只使用本地已有镜像。算例没有使用订单原件、模型密钥或主机目录。

```powershell
docker pull python:3.12-slim
python docs/plan/examples/docker_probe.py --run
```

脚本先解析本地镜像 ID，生成随机容器名称，然后创建、启动、读取结果，最后删除这一个容器。镜像仍保存在本地。教学用标签可以更新，正式评测要记录平台和批准的镜像摘要，并核对实际使用的镜像内容。

**预期结果**如下。它是脚本里的验收目标，未在本文编写环境实测 Docker。输出还应有镜像 ID、容器名称和 `Removed` 回执。

```json
{"sum": 18, "uid": 65534, "read_only": true, "interfaces": ["lo"], "scratch": "ok"}
```

| 字段 | 实际检查 | 不能据此推出的结论 |
|---|---|---|
| `sum` | 通过标准输入传入固定 JSON，算术结果正确 | 全部业务输入都校验过 |
| `uid` | 作业实际以指定的非 root 用户运行 | 整个 Docker 服务没有高权限 |
| `read_only` | 根文件系统报告只读标志 | 所有挂载都只读 |
| `interfaces` | 只观察到回环接口 `lo` | 所有其他部署环境也具有相同网络配置 |
| `scratch` | 可以在指定临时区写入和读回 | 已经测过磁盘、内存和 CPU 限额 |

只有预览时不能声称容器运行成功。只看到程序输出也不能声称回收成功。还应核对容器删除结果与实际配置。

## 4. 沿着脚本读每个选项

脚本用 Python 参数列表启动 Docker CLI，`shell=False`。`PROGRAM` 是代码库内固定的程序，`SAMPLE` 是数据。真正接入时只允许网关填入通过校验的业务数据，不能让模型传入镜像、命令行、程序文本、主机路径、环境变量或 Docker 选项。

| 设置 | 为什么加 | 如何验收 |
|---|---|---|
| `--pull=never` 与已解析镜像 ID | 运行阶段缺镜像立即失败，避免隐式拉取 | 在独立测试环境模拟镜像缺失，确认失败且无本机回退 |
| `--interactive` 配合 `start --attach --interactive` | 经标准输入喂入 JSON，从标准输出拿结果，不需要挂载业务目录 | 检查输入长度、输出结构和退出状态，不分配交互终端 |
| `--network=none` | 计算无需外部网络，保留容器内部回环 | 查看网络模式和接口列表，无需访问外站 |
| `--read-only` | 以只读模式挂载容器根文件系统 | 观察根文件系统标志，另查所有挂载 |
| `--tmpfs=/work:...size=8m,mode=1777` | 给非 root 进程一个受限的临时写入区，设置 `noexec,nosuid,nodev` | 验证可写、容量参数、下一次任务看不到前次标记。临时区不用于保存密钥 |
| `--user=65534:65534`、`--cap-drop=ALL` | 使用指定用户，移除本任务不需要的 Linux 能力 | 记录 UID 和服务端实际配置 |
| `--security-opt=no-new-privileges=true` | 限制进程通过启动其他程序获得新权限 | 检查安全设置，保留 Docker 默认系统调用过滤策略 |
| `--memory=128m`、`--memory-swap=128m` | 演示内存与交换限制，具体支持情况取决于引擎 | 检查引擎警告和实际生效的限制，不支持时标记未验证 |
| `--cpus=0.5`、`--pids-limit=32` | 限制 CPU 时间份额和进程数。CPU 份额不会代替超时 | 核对配置，配合固定的小任务观测延迟、退出与回收 |
| `--log-driver=none` | 练习不需要 Docker 持久化原始业务输出 | 即使关闭该日志，调用进程和调试终端仍能看到输出，另做脱敏 |

8 MiB、128 MiB、0.5 CPU、32 个进程和 20 秒运行等待都是入门参数。下一步从固定合法任务的耗时和峰值需求估算阈值，在目标机器上验证误杀率、资源成本与清理。不要据此承诺任意任务都能完成。

## 5. 从一次练习到真正的执行器

```mermaid
sequenceDiagram
    participant W as Worker
    participant D as Docker 引擎
    participant J as 固定作业
    W->>W: 保存执行编号、镜像、期限和标签
    W->>D: create 固定配置
    D-->>W: 容器编号
    W->>W: 持久化编号并核对实际配置
    W->>D: start 并接入输入输出
    D->>J: 启动并传入已验证的数据
    alt 正常结束
        J-->>W: 受限结果
        W->>D: 查看退出状态和资源记录
    else 超时或取消
        W->>D: 停止并核实容器状态
    end
    W->>D: 删除当前容器并核对
    W->>W: 保存业务结果和清理结果
```

1. **准备。** 执行器持有访问引擎的权限，Web 请求和 Agent 均不能直接控制 Docker。配置表按 `job_id` 选择预审作业。使用固定入口、限制环境、禁止特权模式、禁止挂载 Docker 控制接口、主机家目录和整个仓库。
2. **创建。** 先持久化唯一任务标签与随机名称，再创建容器。拿到 ID 后先记录并检查镜像、网络、挂载、身份和资源限制。不满足约束就删除且不启动。一次算例一个容器。
3. **通信。** 小输入用标准输入。产品版使用 `asyncio.create_subprocess_exec` 或等价受控接口，分别并发、分块读取标准输出与错误流，设置单流上限和总上限。超过限制停止任务并继续安全处理管道，不能无限积累。只有经过结构校验的结果可以返回给模型。
4. **限时。** 对拉起、业务执行、回收分别设期限，并限制全流程时间。终止 Docker CLI 的客户端进程无法证明引擎里的容器已结束。要用已保存的容器 ID 主动停止和核对，失败时进入清理队列。
5. **回收。** 正常、超时、取消、解析错误都走清理。若创建请求超时且未收到 ID，按预先保存的唯一标签和名称核实归属。定期核对过期任务，不清理其他任务的容器。删除失败单独报警，禁止改用本机运行同一程序。
6. **恢复。** 服务重启后检查记录中的任务 ID、容器 ID 和标签是否匹配，不确定就保留证据。不要仅凭“客户端没收到结果”重启一次可能已经完成的任务。

教学脚本只对固定短输出使用 `capture_output=True`，没有完整的并发限流、持久任务表和后台清理。若遇创建超时，可根据脚本先打印的唯一名称，在 Docker Desktop 查看对应容器及 `agentguard.lesson` 标签，核对一致后仅清理该练习实例。

## 6. 执行后端如何选

| 方案 | 适合什么 | 不能替代什么 |
|---|---|---|
| 内存 Spy | 低成本测试拒绝、审批和 Hook 顺序 | 操作系统隔离与真实文件变化 |
| 私有临时工作区 | 可信文件工具、编码、版本冲突和提交 | 运行任意程序的隔离边界 |
| 一任务一容器 | 固定计算，逐任务核对权限和回收，建议首选 | 任意不可信代码的安全保证 |
| 预拉镜像、每次新建容器 | 下一步压缩冷启动成本 | 仍需分别验证每次实例配置与清理 |
| 长驻复用容器 | 仅在启动代价确实过高时研究 | 要额外验证任务间残留、进程和缓存污染，首版不启用 |

**大文件怎么办？** 第一版先限制输入体积。后续比较标准输入与只读挂载的专用快照目录。宿主目录的绑定挂载默认可写，所以由服务端构造独立的最小快照并显式只读，拒绝链接和额外挂载。输出写入独立的暂存区，网关核对文件清单、大小和类型后再按独立授权发布。不能把最终报告目录交给容器自由改写。

## 7. 排错与验证

| 现象 | 先检查 | 正确处理 |
|---|---|---|
| 找不到镜像 | `docker image inspect python:3.12-slim` 和当前上下文 | 明确准备镜像后重试，运行阶段保留禁拉取 |
| 非 Linux 或缺少临时挂载能力 | `docker info`、Docker Desktop 的容器模式 | 切换到目标 Linux 环境，保留失败记录 |
| 结果不匹配 | 输出的五个字段、镜像 ID、引擎版本与警告 | 分清计算错误、约束未满足和环境差异，不能直接删掉限制让测试通过 |
| 运行超时或没有 `Removed` | 此任务唯一名称、标签、容器状态 | 先核实是否仍在运行和归属，再处理清理，不能直接重跑 |
| 有输出但任务仍失败 | 进程退出、结构校验及回收结果 | 将业务状态和回收状态分别展示 |

参考 [Docker 运行参数](https://docs.docker.com/reference/cli/docker/container/run/)、[资源约束](https://docs.docker.com/engine/containers/resource_constraints/)、[网络 none](https://docs.docker.com/engine/network/drivers/none/)、[tmpfs](https://docs.docker.com/engine/storage/tmpfs/)、[绑定挂载](https://docs.docker.com/engine/storage/bind-mounts/)、[引擎权限](https://docs.docker.com/engine/security/)、[默认 seccomp](https://docs.docker.com/engine/security/seccomp/) 和 [Python 子进程](https://docs.python.org/3.11/library/subprocess.html)。

[下一篇 · 文件、结果、审计与恢复](06-runtime.md)
