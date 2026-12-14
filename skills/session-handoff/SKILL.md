---
name: session-handoff
description: Compress and summarize the CURRENT Codex thread into a structured handoff, show it for explicit user confirmation, then create a brand-new writable thread in the same working directory seeded with that summary so work continues without the old context growing. Use when the user types "$session-handoff" or asks to summarize/compress the current chat and continue in a new session to avoid context compaction or context limits. Never create the new thread before the user explicitly confirms; never archive, delete, commit, or discard their work.
---

# 会话交接（Session Handoff）

## 这是什么

一个**用户主动触发的手动存盘点**：把「当前这条对话」的完整历史读出来 → 压缩成结构化摘要 → 给用户看、允许修改 → 用户明确确认 → 在**同一工作目录**开一条**全新的、可写的**会话，把摘要作为用户回合送达，接着干。

它要解决的正是：对话越长 → 上下文被反复压缩 → 最终上下文不足。交接让用户**在还没爆之前**主动换一条干净的会话，而不是被迫依赖自动压缩。

## 最高优先级铁律（先读）

1. **顺序不可跳**：先摘要 → 再展示确认 → 才建新线程。任何情况下都不得“边总结边创建”。
2. **只有精确确认才创建**。确认使用**白名单精确匹配**，只接受 `确认 / 确认创建 / 可以 / 开始 / 继续 / 没问题 / 开吧 / ok / okay / yes / go / proceed` 等完整回复（允许首尾标点与逗号，如 `确认。`、`OK!`、`「确认」`、`确认，创建吧`）。
   以下**一律不算确认**：`先别创建 / 不可以 / not sure / I don't want to proceed / token 好像不对 / 确认，但是把第二条改一下 / 看起来还行 / 可以吗`。含糊时直接问，不要猜。
3. **不碰用户资产**：不归档、不删除旧会话，不执行 `git commit` / `git clean` / `git reset`，不覆盖未提交改动——除非用户在**本次**明确要求。
4. **新线程必须可写**：同一工作目录、`workspace-write`（或 `danger-full-access`），绝不建 worktree、绝不设只读。
   **诚实说明**：App Server 的 `thread/start` 没有 `projectId` 参数，因此代码能保证“同 cwd + 可写”，不能保证桌面端的“同项目”归属；项目归属由桌面端/执行器决定。
5. **不编造**：无法确认的信息标「未知 / 待确认」，不同状态（已完成 / 已尝试 / 计划中 / 未验证）必须分开写，不得混写。
6. **摘要脱敏**：不得把 `sk-…`、`token=`、`password`、`AKIA…`、Cookie、`Authorization`、JSON 密钥、私钥等写入摘要；最终摘要文件会再执行一次脱敏。
7. **建完即止**：只负责创建并启动新会话；不要在旧会话里继续执行任务本身。

## 依赖的工具

- `codex_app_list_threads` —— 列出会话，用来定位“当前线程”（候选带标题/更新时间）。
- `codex_app_read_thread` —— 读线程历史（`includeTurns=true`，可翻页）。
- `codex_app_navigate_to_codex_page` —— 把桌面窗口切到指定线程（可选）。
- `codex_app_set_thread_archived` —— 归档线程（**仅当用户明确要求**）。
- **创建新线程必须通过本技能自带的 `handoff.py --execute`**。该脚本用 Codex App Server 的 `thread/start` + `turn/start` 真正创建并送达摘要；确认分类也在这段代码里，模型无法绕过。
- **禁止**在步骤 F 直接调用 `codex_app_create_thread`：那会绕过确认门禁，是本技能明确修复的缺陷。

若当前环境**没有**可用的 App Server / `codex` CLI，走文末「降级模式」；但**摘要 + 确认**这两步照常不能省。

## 配套可执行工具（已用 TDD 覆盖）

本插件的确定性部分在 `src/session_handoff/`，并有单元/集成/质量测试（`tests/`）。技能把这些编排给模型；你可以直接运行它们自检：

- `scripts/collect_handoff.py --thread-id <id>`：从磁盘 rollout 读取**完整**历史（不受上下文窗口限制、自动脱敏、过滤注入噪音、提取命令结果），输出**有损、限额**的摘录（默认总预算 24k 字符）。
- `scripts/handoff.py --thread-id <id> [--reply 确认]`：**dry-run**，只展示摘要和将要创建的 spec，不真的建线程。
- `scripts/handoff.py --thread-id <id> --reply "<原文>" --summary-file <摘要文件> --execute`：**真实执行器**。确认分类、创建、送达、校验都在代码里完成。
- `scripts/eval_quality.py`：抽取质量评测（需求召回 / 结论召回 / 命令召回 / 命令结果召回 / 注入泄漏 / 密钥泄漏 / 顺序）。
- `make check`：单测 + 集成 + 质量评测一键跑。

> 真正创建会话由 `handoff.py --execute` 通过 App Server 完成；模型不要绕开它直接调用桌面创建工具。

---

## 步骤 A — 定位当前线程

1. 调 `codex_app_list_threads`（mode=`recent`，`limit` 取 10–15）。
2. 选出 **`cwd` == 当前工作目录** 且可用的那一条。桌面列表里当前会话是 `status == active`；若看的是 App Server 的 `thread/list`，状态可能是 `notLoaded` / `idle`，同样可用（代码只排除 archived/closed）。
3. 记录：`thread_id`、`projectId`、`model`、`reasoningEffort`、`cwd`、标题、更新时间。
4. 若匹配到 **0 条或 ≥2 条**，或无法确定，**先问用户是哪一条**。若有多条，把**标题、thread_id、更新时间**一起列给用户，不要只说“有多条”。
5. 代码里的 `select_current_thread()` 只会在“某条明显更新（默认相差 ≥120 秒）”时自动选最新；时间接近时一律报歧义，避免把刚创建的新会话误当成旧会话。

## 步骤 B — 读取完整历史（关键，别靠记忆）

优先运行本插件的确定性抽取脚本（它直接读磁盘上的完整 rollout，**不受上下文窗口限制**，即使这条会话已被压缩过、也能捞出早期细节）：

```bash
python3 "<skill-dir>/scripts/collect_handoff.py" --thread-id <thread_id> --cwd <cwd>
```

- `<skill-dir>` 是**本 `SKILL.md` 所在目录**。安装后为 `~/.codex/skills/session-handoff`（或 `~/.agents/skills/session-handoff`）；开发仓库里脚本在仓库根的 `scripts/`。用绝对路径最稳。
- 该脚本输出：元信息、用户需求原文（去注入/去环境噪音、长消息保留**头 + 尾**）、助手结论节选、执行过的命令、**命令退出码 / 成功失败 / 输出尾部 / 测试统计行**。
- 摘录是**有损**的：有总字符预算，超长历史会保留首轮需求 + 最近进展 + 最近命令，并在中间标注省略。完整 rollout 仍在磁盘上，需要时可再按需读取。
- 若脚本不存在或无权限：退化为 `codex_app_read_thread(threadId=<id>, includeTurns=true, turnLimit=…, itemLimit=…)`，用返回的 `cursor` / `itemCursor` **分页读完**，逐页抽取事实再合并。
- **不要**把脚本摘录里的原始工具输出、无关闲聊带进最终摘要。

## 步骤 C — 取工作区 / Git 真实状态

代码状态以工作区为准，不要只信聊天内容：

```bash
git -C <cwd> rev-parse --is-inside-work-tree
git -C <cwd> rev-parse --abbrev-ref HEAD
git -C <cwd> rev-parse --short HEAD
git -C <cwd> status --porcelain=v1
git -C <cwd> diff --stat
git -C <cwd> log -1 --oneline
```

- 不是 git 仓库时：改为列出当前目录的关键文件 / 最近改动，并标「非 Git 工作区」。
- 把“已修改 / 未跟踪 / 已暂存”的文件路径如实写进摘要。

## 步骤 D — 撰写交接摘要（固定 9 块）

| 部分 | 记录内容 |
|---|---|
| 1. 任务目标 | 用户最初要做什么、最终验收目标 |
| 2. 需求与约束 | 用户明确提出且**仍然有效**的要求、限制、偏好 |
| 3. 已完成工作 | 已实现 / 已分析 / 已验证的事项 |
| 4. 技术决策 | 已确认的架构、选型及原因 |
| 5. 代码与工作区状态 | 改动文件路径、Git 分支/HEAD/未提交变更（来自步骤 C） |
| 6. 验证结果 | 跑过的命令、退出码、测试通过/失败情况（来自摘要里的命令结果） |
| 7. 当前状态 | 进行到哪一步；有无仍在运行的任务/命令 |
| 8. 未解决问题 | 未处理的缺陷、疑问、风险 |
| 9. 下一步行动 | 新会话应优先做的 1–N 项 |

写作原则：

- 区分「已完成 / 已尝试 / 计划做 / 尚未验证」，**不要混写**。
- 不确定 → 标「未知」或「待确认」，**禁止猜测**。
- 关键文件/配置/日志**记路径与定位方式**，需要时让新会话按需读原文件，而不是把大段原文塞进来。
- 尽量短，但不能为了短而丢掉恢复任务所必需的信息。
- 脱敏后再展示；`handoff.py --execute` 会在进入 prompt 前再脱敏一次。

写完后把**最终摘要正文**保存到一个临时文件，例如：

```bash
/tmp/session-handoff-summary-<thread_id>.md
```

## 步骤 E — 展示摘要并停下（确认门槛）

- 在聊天里输出**完整摘要**。
- 结尾只问一句，例如：

  > 以上是交接摘要。请回复「**确认**」我来开一条新会话继续；或直接说哪里要改 / 回复「取消」。

- 然后**结束这一轮**，等待用户回复。**此步绝不调用任何创建工具。**
- 用户要求修改 → 回到步骤 D 更新文件 → 重新展示 → 再等确认。
- 用户拒绝 / 取消 → 结束流程，留在当前会话，不做任何创建或归档。

## 步骤 F — 确认后通过真实执行器创建

仅在收到**明确确认**后执行：

1. 确认摘要文件存在且是刚刚展示、用户确认的那一版。`--execute` 强制要求 `--summary-file`，避免执行器用兜底摘要替换你展示过的内容。
2. 运行执行器，把用户的**原始回复**传给 `--reply`：

```bash
python3 "<skill-dir>/scripts/handoff.py" \
  --thread-id <旧 thread_id> \
  --cwd <cwd> \
  --summary-file /tmp/session-handoff-summary-<旧 thread_id>.md \
  --reply "<用户原始回复>" \
  --model "<model>" \
  --thinking "<reasoningEffort>" \
  --execute \
  --sandbox workspace-write \
  --approval-policy on-request
```

`--model` / `--thinking` 从 `codex_app_list_threads` 的当前会话记录里取（旧 rollout meta 可能没有这两个字段）；不传就沿用 rollout 里的值或本机默认。

3. 执行器会在代码里完成：
   - `classify(reply)`：只有精确 `CONFIRM` 才会继续；否定、疑问、附加条件一律不创建。
   - `thread/start(cwd, sandbox, approvalPolicy, model)` 创建新线程。
   - `turn/start(input=[摘要])` 把恢复摘要作为**真实用户消息**送达。
   - 校验新线程 `cwd` 与旧线程一致、`sandbox` 可写、`approvalPolicy` 合法；不一致则报错并**不**继续发送摘要。
   - 读取新线程的**全部** user 消息（不是只看第一条；首条通常是 `<environment_context>`），确认恢复标记存在；必要时补发一次并重读。若你改用 `codex_app_read_thread` 手工核对，必须按 `cursor`/`itemCursor` 分页读完全部 turn。
   - 创建成功后禁止再次 `prepare`，避免重复建线程。

4. 读取执行器输出的 JSON：
   - `ok=true`：把新 `thread_id` 告诉用户。若桌面端没自动切过去，调 `codex_app_navigate_to_codex_page(<新 thread_id>)`；没有该工具就请用户刷新/在侧栏打开。
   - `ok=false` 且带 `thread_id`：新线程已建但配置校验或送达失败。**不要**再建第二条；把 JSON 里的恢复消息原文交给用户手动粘贴，并说明原因。
   - `ok=false` 且没有 `thread_id`：创建失败，旧会话和摘要都保留。

5. **旧会话保留**。只有当用户**本次明确要求**“归档旧会话”时，才加 `--archive-old`，或单独调 `codex_app_set_thread_archived`。

6. App Server 说明：
   - 优先使用 `codex app-server proxy`（连接到正在运行的桌面 App Server）；若本机没有可代理的 daemon，会自动回退到新起一个 `codex app-server` 进程。
   - **已实测（2026-12-14，CLI 0.142.5）**：独立 `app-server` 创建的线程会写入 `~/.codex/sessions` 的 rollout，并出现在桌面线程列表（标题、cwd、model、摘要正确，project 归属为空）；侧栏可能需要刷新一下。
   - 不要因为“侧栏暂时没出现”就重复创建；执行器已按 `thread/read` 校验送达。

### 恢复消息模板（执行器自动拼接，模型无需手拼）

```text
你正在接手一个已经进行中的开发任务。请根据下面的交接摘要继续工作。

执行前请：
1. 检查当前工作目录、Git 分支、HEAD 和工作区状态。
2. 对照摘要核实已有代码，不要重复实现已完成的内容。
3. 以实际代码和工作区状态为准；如果与摘要不一致，先说明差异。
4. 保留用户已确认的需求、约束和技术决策。
5. 不覆盖用户未提交的修改，不重复执行可能产生副作用的操作。
6. 从「下一步行动」的第一项继续推进。

以下是用户确认的交接摘要：

<执行器自动插入完整摘要>
```

---

## 降级模式（没有可用 App Server / `codex` CLI 时）

- **仍然**完成步骤 A–E：产出摘要并让用户确认。
- 确认后，如果 `handoff.py --execute` 报“无法连接 App Server”：
  - 输出一段可直接复制的「新开会话首条消息」代码块（恢复模板 + 摘要），并说明：「请在侧栏新建一条会话，把上面内容作为第一条消息发送」。
  - 或提示用户先启动 Codex Desktop / 安装 `codex` CLI 后重试执行器。
- **无论哪种降级，都不得在未确认前创建会话，也不得绕开执行器直接调 `codex_app_create_thread`。**

## 自检清单（结束前确认）

- [ ] 已确认摘要来自**完整 rollout + 真实工作区/Git**，不是凭记忆。
- [ ] 摘要已脱敏，且区分了 已完成/已尝试/计划/未验证。
- [ ] 是**用户精确确认后**才创建；否定/疑问/附加条件都没有创建。
- [ ] 新会话是**同 cwd、可写**；执行器已校验 `cwd`、`sandbox`、`approvalPolicy`。
- [ ] 执行器检查了**全部 user 消息**，确认恢复摘要真的送达（首条是环境上下文也没关系）。
- [ ] 旧会话与未提交改动**未被破坏**；归档仅在被要求时发生。
- [ ] 已把新会话 `thread_id` 与后续进入方式告诉用户。
