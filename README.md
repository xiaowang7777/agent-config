# Codex 个人配置仓库（AGENTS.md / Subagents / Skills）

本仓库用于统一沉淀与同步个人 Codex 配置，包含全局规范 `AGENTS.md`、17 个 Subagent 定义以及 63 个精选 Skill（已合并 `~/.codex/skills` 与 `~/.agents/skills`，去重并以新版 `lark-*` 为准，剔除公司内网业务 skill 与本地命令白名单），方便在新电脑上快速恢复工作流。

## 目录结构

```text
agent-config/
├── AGENTS.md          # 全局开发规范、工作流编排与行为约束
├── agents/            # 17 个 Subagent 配置（*.toml）
├── skills/            # 63 个去重合并后的 Skill 目录
├── install.sh         # 一键安装脚本（复制模式 + 自动备份）
└── README.md          # 本说明文档
```

### 包含内容概览

1. **`AGENTS.md`**
   - Subagent 委派与分工规范
   - 方案设计与编码、测试、工程流程规范
   - 计划模式、自我改进循环、验证与 Bug 修复流程
   - Figma 设计稿绘制与独立审查协同流程
   - PRD 生成与独立只读审核协同流程
   - 产品文案与运营审核流程

2. **`agents/`（17 个 Subagent）**
   - 需求、PRD 与架构：`requirement-code-scanner`、`architect`、`doc-updater`、`prd-writer`、`prd-reviewer`
   - 开发与构建：`implementation-worker`、`tdd-guide`、`build-error-resolver`、`go-build-resolver`、`refactor-cleaner`、`e2e-runner`
   - 审查与安全：`code-reviewer`、`adversarial-code-reviewer`、`database-reviewer`、`security-reviewer`
   - 设计协同：`figma-designer`、`figma-design-reviewer`

3. **`skills/`（63 个 Skill）**
   - **开发与工程实践**：`backend-patterns`、`clickhouse-io`、`coding-standards`、`configure-ecc`、`content-hash-cache-pattern`、`cost-aware-llm-pipeline`、`deployment-patterns`、`e2e-testing`、`enforce-tdd-testing-standards`、`eval-harness`、`go-integration-testing`、`java-coding-standards`、`regex-vs-llm-structured-text`、`search-first`、`security-scan`、`skill-stocktake`、`strategic-compact`、`tdd-workflow`、`testcontainers-go`、`verification-loop`
   - **设计与前端**：`animate`、`banner-design`、`brand`、`design`、`design-system`、`figma-design-quality`、`frontend-design`、`impeccable`、`ui-styling`、`ui-ux-pro-max`
   - **飞书 / Lark 生态（28 个，v1.1.0 新版）**：`lark-approval`、`lark-apps`、`lark-attendance`、`lark-base`、`lark-calendar`、`lark-contact`、`lark-doc`、`lark-drive`、`lark-event`、`lark-im`、`lark-mail`、`lark-markdown`、`lark-meeting`、`lark-minutes`、`lark-note`、`lark-okr`、`lark-openapi-explorer`、`lark-shared`、`lark-sheets`、`lark-skill-maker`、`lark-slides`、`lark-task`、`lark-vc`、`lark-vc-agent`、`lark-whiteboard`、`lark-wiki`、`lark-workflow-meeting-summary`、`lark-workflow-standup-report`
   - **产品、效率与工具**：`a-share-daily-review`、`gddy`、`meegle`、`product-copy-review`、`visa-doc-translate`

> **未纳入仓库的内容**：
> - `~/.codex/skills/.system/`（Codex 内置系统 Skill，由客户端自行维护）
> - `fuke-sql`、`erp-mock-test-data`（公司内部业务相关 Skill）
> - `~/.codex/rules/default.rules`（特定项目的本地历史命令白名单）
> - `~/.codex/config.toml` 与 `auth.json`（含个人认证信息、代理及本地项目路径配置）

---

## 新电脑快速安装

### 1. 克隆仓库

```bash
git clone git@github.com:xiaowang7777/agent-config.git ~/agent-config
cd ~/agent-config
```

### 2. 预览安装（可选）

先使用 `--dry-run` 查看将要备份和复制的文件，不会修改本机目录：

```bash
./install.sh --dry-run
```

### 3. 一键安装

```bash
./install.sh
```

脚本默认会将文件**复制**到 `~/.codex/`（或环境变量 `$CODEX_HOME` 指定目录）：
- `AGENTS.md` → `~/.codex/AGENTS.md`
- `agents/*.toml` → `~/.codex/agents/`
- `skills/*` → `~/.codex/skills/`

**备份与安全机制**：
- 如果目标位置已有同名文件或目录，脚本会自动备份到 `~/.codex/backups/<时间戳>/` 后再覆盖。
- 脚本**不会**删除或覆盖 Codex 内置的 `~/.codex/skills/.system/`，也**不会**修改 `auth.json` 和 `config.toml`。

#### 仅安装部分配置

```bash
./install.sh --only agents-md   # 仅安装 AGENTS.md
./install.sh --only agents      # 仅安装 subagents
./install.sh --only skills      # 仅安装 skills
```

### 4. 开启 Codex Subagent 支持（`config.toml`）

安装完成后，确保 `~/.codex/config.toml` 中启用了多 Agent 特性（`install.sh` 也会自动检测并提示）：

```toml
[features]
multi_agent = true

[agents]
max_threads = 15
max_depth = 1
job_max_runtime_seconds = 1800
```

> 如果你的 Subagent 中配置的模型名称（如 `agents/*.toml` 里的 `model` 字段）与新环境可用的模型不一致，可按需调整对应 `.toml` 文件中的 `model` 或使用 Codex 默认模型。

### 5. 验证安装

检查目标目录是否已就绪，然后重启 Codex 客户端 / 新开终端会话即可生效：

```bash
ls -la ~/.codex/AGENTS.md
ls -1 ~/.codex/agents | wc -l    # 预期 17
ls -1 ~/.codex/skills | wc -l    # 包含 .system 在内（自定义 skill 63 个）
```

---

## 可选外部依赖说明

部分 Skill 依赖对应的 CLI 工具与本机登录态，新电脑若需使用对应能力再按需安装：
- **`lark-*` 系列**：需要安装 `lark-cli` 并完成认证授权（参考 `skills/lark-shared/SKILL.md`）。
- **`meegle`**：需要安装 `meegle` CLI 并登录（`meegle auth login --host project.feishu.cn`）。
- **`gddy`**：需要安装 GoDaddy CLI `gddy`。
- **`figma-designer` / `figma-design-reviewer`**：需要配置 Figma MCP 并授权登录。

---

## 日常更新与回流

### 从仓库同步到本机

```bash
cd ~/agent-config
git pull
./install.sh
```

### 将本机新增/修改的配置同步回仓库

如果你在 `~/.codex/` 中修改了 `AGENTS.md`、某个 Subagent 或 Skill，将其复制回仓库后提交即可：

```bash
cp ~/.codex/AGENTS.md ~/agent-config/AGENTS.md
cp ~/.codex/agents/<name>.toml ~/agent-config/agents/
# 若更新了某个 skill：
rm -rf ~/agent-config/skills/<skill-name>
cp -Rp ~/.codex/skills/<skill-name> ~/agent-config/skills/
```

> 注意：如果本机同时存在旧的 `~/.agents/skills/`（例如旧版或重复的 `lark-*`），统一安装到 `~/.codex/skills/` 后可按需清理 `~/.agents/skills/` 中重复项，避免 Codex 加载重复的同名 Skill。
