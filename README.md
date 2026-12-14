# Codex Session Handoff

把**当前** Codex 会话压缩成一份结构化交接摘要，先给你确认/修改；确认后在**同一工作目录**开一条**全新的可写会话**，把摘要作为真实用户回合送达，接着干。

用途：对话越长，上下文会被反复压缩、最终不够用。这个工具让你在「还没爆之前」主动建立一个**手动存盘点**，换一条干净线程继续。

## 它做什么 / 不做什么

- **做**：读取完整 rollout（不受窗口限制）→ 生成**有损、限额**的历史摘录 → 生成摘要 → **代码里的精确确认门禁** → 同 cwd、可写的新会话 → 校验 `cwd` / `sandbox` / 送达。
- **不做**：不替代自动压缩、不自动归档/删除旧会话、不 `git commit`、不覆盖未提交改动、不在未确认时建会话。
- **边界**：App Server 的 `thread/start` 没有 `projectId` 参数，所以能保证“同 cwd + 可写”，不能保证桌面端的“同项目”归属；项目归属由桌面端/执行器决定。

## 安装（跨平台一键安装）

**macOS / Linux / WSL / Git Bash：**

```sh
curl -fsSL https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.sh | sh
```

**Windows（PowerShell 5.1+）：**

```powershell
irm https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.ps1 | iex
```

一键安装会从 GitHub 下载源码包（不依赖本机 `git`），装到 `~/.codex/skills/session-handoff`（Windows 为 `%USERPROFILE%\.codex\skills\session-handoff`），并在安装目录内自动跑一遍测试 + 质量评测自检。**需要本机有 Python 3.8+**。

带参数 / 升级 / 指定版本：

```sh
# 覆盖升级 + 不复制测试
curl -fsSL https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.sh | sh -s -- --force --no-tests
# 指定分支、标签或提交
curl -fsSL https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.sh | SESSION_HANDOFF_REF=v0.3.1 sh
# 卸载
curl -fsSL https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.sh | sh -s -- --uninstall
```

```powershell
# 覆盖升级（ScriptBlock 形式才能传参）
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.ps1))) -Force

# 指定分支、标签或提交
$env:SESSION_HANDOFF_REF = "v0.3.1"
irm https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.ps1 | iex
```

### 从本地仓库安装

```bash
cd /path/to/codex-session-handoff
./install.sh                  # 装到 ~/.codex/skills/session-handoff（对所有项目生效）
./install.sh --scope agents   # 也可装到 ~/.agents/skills
./install.sh --no-tests       # 不复制测试，包更小
./install.sh --force          # 覆盖已安装
./install.sh --uninstall      # 卸载
```

```powershell
cd path\to\codex-session-handoff
.\install.ps1                              # 装到 %USERPROFILE%\.codex\skills\session-handoff
.\install.ps1 -Scope agents               # 也可装到 %USERPROFILE%\.agents\skills
.\install.ps1 -NoTests                    # 不复制测试，包更小
.\install.ps1 -Force                      # 覆盖已安装
.\install.ps1 -Uninstall                  # 卸载
# 若执行策略拦截：powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Force
```

安装器把技能做成**自包含包**（`SKILL.md` + `lib/session_handoff` + `scripts/` + `tests/`），不依赖本仓库路径；安装后会在安装目录内自动跑一遍测试 + 质量评测自检。

**生效方式**：打开**新的** Codex 会话或重启应用，让技能索引重新加载，然后输入 `$session-handoff`。

- 个人技能是**全局**的：装一次，所有项目都能用，不需要每个项目单独安装。
- 可环境变量覆盖：`CODEX_HOME`、`PYTHON`、`SESSION_HANDOFF_REPO`（fork 的 `owner/repo`）、`SESSION_HANDOFF_REF`（分支/标签/提交）。
- 若想以插件/marketplace 方式分发，见文末「作为插件分发（可选）」。

## 目录结构

```text
.codex-plugin/plugin.json        # 插件声明（无 MCP server）
skills/session-handoff/SKILL.md  # 模型侧技能：流程 + 铁律（确认门禁 + 执行器）
src/session_handoff/             # 确定性核心（仅标准库，可测）
  digest.py        # rollout JSONL → 有损、限额的历史摘录（脱敏/过滤注入/头尾截断/命令结果）
  redact.py        # 密钥脱敏（env/JSON/Header/Cookie/URL/云厂商 token/JWT/私钥）
  locate.py        # 定位 rollout / 选择当前线程 / 读取 Git 状态
  confirm.py       # 精确白名单确认分类器（CONFIRM/MODIFY/CANCEL/AMBIGUOUS）
  orchestrator.py  # 确认门禁下的 A–F 全流程（校验 cwd/sandbox、扫描全部 user 消息）
  app_server.py    # 真实执行后端：Codex App Server JSON-RPC（thread/start + turn/start）
  backends.py      # MockBackend（测试）/ DryRunBackend（演示）
  summarizer.py    # 恢复模板 + 确定性兜底摘要器
  quality.py       # 抽取质量（偏差）指标
  fixtures.py      # 合成会话 + 真值（ground truth）
  cli.py           # 三个 CLI 入口
tests/                           # unittest：单元 + 编排流程 + 质量 + App Server + 集成
scripts/                         # 薄包装 CLI
  collect_handoff.py  handoff.py  eval_quality.py  run_all.sh
install.sh / install.ps1         # 通用安装器：macOS/Linux（bash）/ Windows（PowerShell）
Makefile                         # make test / quality / demo / check
codex-session-handoff-product-plan.md  # 原始产品方案（背景）
```

## 作为技能使用（Codex Desktop）

在 Codex 里输入：

```text
$session-handoff
```

技能会：定位当前线程（多条 active 时列出标题/时间让你选）→ 用脚本读取完整 rollout + Git 状态 → 生成 9 段式摘要并**停下等你确认** → 你回精确的「确认」后，运行 `handoff.py --execute`。执行器在代码里判断确认，用 App Server 的 `thread/start` 创建同 cwd、可写的新线程，并用 `turn/start` 把摘要作为**真实用户消息**送达；随后校验 `cwd`/`sandbox`/`approvalPolicy`，读取**全部** user 消息确认恢复标记存在，缺失才补发一次。

回复「取消」、否定（如「先别创建」）、疑问（如「可以吗」）或附加条件（如「确认，但是改一下」）都不会创建任何线程。

> 创建新线程**必须**通过 `handoff.py --execute`；技能明确禁止直接调用 `codex_app_create_thread`，因为那会绕过确认门禁。

## 可执行工具（CLI）

```bash
# 读取某线程的完整 rollout，输出有损、限额的历史摘录
python3 scripts/collect_handoff.py --thread-id <threadId>
python3 scripts/collect_handoff.py --cwd "$PWD" --max-chars 24000 --out /tmp/digest.md

# dry-run 跑完整流程（不会真的建线程）
python3 scripts/handoff.py --thread-id <threadId> --reply "看起来还行"   # -> 不创建
python3 scripts/handoff.py --thread-id <threadId> --reply "确认"          # -> dry-run 打印将要创建的 spec

# 真实创建（确认门禁 + App Server 创建 + 送达 + 校验）
python3 scripts/handoff.py --thread-id <threadId> \
  --summary-file /tmp/handoff-summary.md \
  --reply "确认" --execute --sandbox workspace-write --approval-policy on-request

# 提取质量（偏差）评测
python3 scripts/eval_quality.py
python3 scripts/eval_quality.py --verbose
```

`--execute` 强制要求 `--summary-file`，确保发送的是用户确认过的摘要，而不是兜底模板。它会优先尝试 `codex app-server proxy`（连接正在运行的桌面 App Server）；若没有可代理的 daemon（实测本机当前即如此），会自动回退到新起 `codex app-server`。回退模式创建的线程会写入 `~/.codex/sessions` 的 rollout，并出现在桌面线程列表（标题、cwd、model、摘要均正确，仅 project 归属为空）；侧栏可能需要刷新一下才会出现。

## 开发与测试（TDD）

```bash
make test      # 单元 + 编排流程 + 质量 + App Server + 集成（95 个用例）
make quality   # 提取质量基线
make check     # 上面两个一起
./scripts/run_all.sh  # 等价一键校验
```

测试分层：

| 层 | 覆盖内容 |
|---|---|
| 单元 | 脱敏、JSONL 解析、注入过滤、命令去重、头尾截断、总预算、命令结果、定位、线程选择、Git 状态、精确确认分类 |
| 编排流程 | 准备→待确认→（含糊/修改/取消/确认）；**否定与疑问绝不创建**；重复 prepare 被拒绝；创建失败保留摘要；创建后校验 cwd/sandbox；扫描**全部** user 消息并重试；最终摘要强制脱敏 |
| App Server | `thread/start` / `turn/start` 调用、返回配置校验、`thread/read` 读取全部 user 消息、turn 失败保留 thread_id |
| 质量 | 抽取保真度（需求/结论/命令/命令结果/注入/密钥/顺序），并含“指标能报红”的负向用例 |
| 集成 | 真实 rollout 文件 + 默认定位器 + 三个 CLI 子进程 + `--execute` 门禁路径 |

## 提取质量（偏差）评测

摘要由模型撰写，但模型读的**底座**是确定性 digest。若 digest 丢了需求、丢了结论、丢了命令结果、混入注入内容、或漏脱敏，摘要必然有偏差。所以直接对 digest 量化评估：

| 指标 | 含义 | 门槛 |
|---|---|---|
| `user_recall` | 用户关键需求是否保留 | 1.00 |
| `assistant_recall` | 助手结论/进度是否保留 | ≥ 0.90 |
| `command_recall` | 执行过的关键命令是否保留 | ≥ 0.90 |
| `output_recall` | 命令的退出码/测试统计/输出尾部是否保留 | 1.00（有真值时） |
| `injection_leaks` | 环境/技能注入块是否泄漏进摘要 | 0 |
| `secret_leaks` | 密钥是否泄漏（应为 0） | 0 |
| `order_ok` | 关键需求顺序是否保持 | True |
| `user_count_match` | 用户真实消息条数是否准确 | True |

当前基线（`make quality`）：

```text
basic            passed=True  user_recall=1.00 assistant_recall=1.00 command_recall=1.00 output_recall=1.00 inject_leak=0 secret_leak=0 order_ok=True
long_compacted   passed=True  user_recall=1.00 assistant_recall=1.00 command_recall=1.00 output_recall=1.00 inject_leak=0 secret_leak=0 order_ok=True
noise            passed=True  user_recall=1.00 assistant_recall=1.00 command_recall=1.00 output_recall=1.00 inject_leak=0 secret_leak=0 order_ok=True
secrets          passed=True  user_recall=1.00 assistant_recall=1.00 command_recall=1.00 output_recall=1.00 inject_leak=0 secret_leak=0 order_ok=True
RESULT: PASS
```

其中 `long_compacted` 模拟“已多次压缩的超长会话”，用于验证**早期硬性需求仍能被抽取保留**（`Chrome 90` 那条）。`secrets` 模拟密钥/令牌，验证**零泄漏**。另有 1000 条用户消息的超长历史测试，验证 digest 总字符预算生效、首尾需求都保留。

## 真实验证记录（2026-12-14，Codex CLI 0.142.5）

| 项目 | 结果 | 证据 |
|---|---|---|
| 独立 `codex app-server` 建线程 | 成功 | `thread/start` 返回 `cwd=/tmp/sh-probe`、`sandbox=workspaceWrite`、`approvalPolicy=on-request` |
| 摘要作为真实用户回合送达 | 成功 | `thread/read` 中 user 消息即 prompt |
| 落盘 | 成功 | 生成 `~/.codex/sessions/2026/12/14/rollout-*-<新 thread_id>.jsonl` |
| 桌面可见 | 成功 | `codex_app_list_threads` 能看到新线程，标题/`cwd`/`model`/摘要正确，`projectId=null` |
| `model` + `thinking` 透传 | 成功 | 显式传 `deepseek/deepseek-v4.1-flash` / `high` 后返回值与桌面列表一致 |
| 探测线程清理 | 成功 | `thread/archive` 后从桌面列表消失 |
| `codex app-server proxy` | 未验证 | 本机无 socket daemon，`proxy` 直接失败并自动回退到独立进程 |

探测用的临时线程均已归档，未触碰用户现有会话。

## 设计取舍

- **确认门禁落在真实执行路径上**：`handoff.py --execute` 在代码里调用 `classify()`；只有精确 `CONFIRM` 才走 `thread/start`。模型侧不再允许直接 `codex_app_create_thread`。
- **保真优先，但不假装“全量摘要”**：读取磁盘完整 rollout，然后生成有损、限额摘录；长消息保留头+尾，超长历史保留首轮需求+最近进展+最近命令，并明确标注省略。
- **命令结果也进入摘要**：解析 `CommandExecution` / `function_call_output`，保留退出码、成功失败、输出尾部和测试统计行，单条输出有上限并脱敏。
- **同目录可写**：`thread/start` 显式传 `cwd` + `sandbox=workspace-write` + `approvalPolicy`；创建后校验返回值，只读或目录不一致直接失败，不继续发送摘要。
- **不重复建线程**：创建成功后 `prepare()` 被拒绝；执行器只在用户明确开始新一轮时才允许 `reset()`。

## 作为插件分发（可选，进阶）

个人技能是推荐方式。若要用 Codex 的 marketplace 机制分发，本机已启用插件的模式是：在 `~/.codex/config.toml` 增加一个 **local marketplace** 和一个 plugin 开关，例如：

```toml
[marketplaces.session-handoff]
source_type = "local"
source = "/absolute/path/to/codex-session-handoff"

[plugins."session-handoff@session-handoff"]
enabled = true
```

注意：不同 Codex 版本的 marketplace 扫描规则可能要求插件位于源目录的子目录下（本机的 `codex-wps` 即 `源目录/子目录/.codex-plugin/plugin.json` 结构）。启用后仍需重载技能索引。若不确定，优先用 `./install.sh` 的个人技能方式，最稳、最通用。

## 已知边界

- `handoff.py --execute` 依赖本机 `codex` CLI 的 App Server。`proxy` 需要正在运行的 daemon；没有时回退到独立 `app-server`（自动回退已验证）。独立进程创建的线程会落盘并出现在桌面线程列表，但侧栏可能需要刷新；`proxy` 传输方式本身尚未在本机端到端验证。
- App Server 不提供 `projectId`；技能保证同 cwd + 可写，不保证项目归属。
- `handoff.py --execute` 需要该线程的 rollout 文件（通常每条跑过的会话都有）；若线程刚建、还没产生 rollout，执行器会报错并提示改走降级模式，不会盲建线程。
- 摘要仍是有损压缩；新会话首轮被要求先核对工作区、发现差异先说明。
- 脱敏是启发式最佳努力：覆盖常见 env/JSON/Header/Cookie/URL/云厂商 token/JWT/私钥格式，但不能保证识别所有自定义密钥格式；最终摘要和命令输出都会再过一遍脱敏。
