# DSH Weekly Agent

一个给 **DeepSeek Harness（DSH）** 使用的本地周报插件：在 DSH 左侧栏点击 **“生成周报”**，用系统文件夹选择框选定任意项目目录，插件会立刻打开一个新的 DSH 会话，根据该目录相对上次成功基线的文件变化，自动写出一份可核验的工作周报。

> [!NOTE]
> 当前版本针对 **Windows + DSH Desktop 0.3.0-rc.5** 验证。它不是独立聊天应用，也不是 DeepSeek 官方插件。

## 功能

- **从界面选目录**：不再手动修改配置文件里的 `project_root`。点击按钮即可用 DSH 的原生文件夹选择框选择项目。
- **选择后立即生成**：自动新建独立会话、发送任务、读取证据、写报告并收尾，不需要定时任务或手动输入提示词。
- **按目录独立记忆**：每个目录有自己的 SHA-256 内容快照基线，互不干扰。
- **增量证据**：第二次及以后只报告相对上次成功基线的新增、修改、删除，并附上有界的文本 diff。
- **证据不足不编造**：明确区分文件变化与业务验收，不编造工时、业绩、上线状态或测试通过。
- **失败不丢进度**：报告未合格就不更新基线；同一目录的 `prepare` / `finalize` / `reset` 使用系统文件锁串行化，快速重复点击不会覆盖 pending 证据。
- **本地优先**：基线与报告都保存在本机，报告不会自动上传；只有生成报告时所需证据会进入你配置的模型请求。

## 工作流程

```text
点击侧边栏“生成周报”
        │
        ▼
DSH 原生文件夹选择框 ──取消──▶ 不创建任何任务
        │ 选择文件夹
        ▼
新建独立 DSH 会话“周报 · 项目名”并自动发送即时任务
        │
        ▼
tools/instant_report.py prepare --project-root <目录>
  首次：建立该目录的内容基线
  之后：与上次成功基线比较，生成 pending-evidence.md
        │
        ▼
周报 Agent 按 prompts/instant-weekly.md + templates/weekly-report.md 写报告
        │
        ▼
tools/instant_report.py finalize --report <报告路径>
  报告合格（存在、非空、无占位符）后才推进基线
```

## 快速开始

### 1. 准备

- 已安装并能正常使用 DeepSeek Harness Desktop（开发时使用 `0.3.0-rc.5`）。
- `python` 命令可在 PowerShell 中运行（只用标准库；开发时使用 Python 3.13，3.11+ 应可运行）。
- 把本仓库放到下面的默认目录：

  ```powershell
  git clone https://github.com/mansui1201-coder/dsh-weekly-agent.git D:\deepseek_workplace\weekly-agent
  ```

  当前界面的客户端脚本在 `client.js` 里有一个 `AGENT_HOME` 常量指向该目录。如果克隆到别处，请把该常量改成你的 `weekly-agent` 绝对路径，再重新加载插件。

### 2. 安装到 DSH

在 DSH 的 **插件（Plugins）→ 添加插件** 中选择这个 `weekly-agent` 目录，安装并启用 `@local/weekly-agent`。

如果你是 DSH Agent，也可以使用 DSH 的插件管理能力安装本地 bundle。安装后刷新页面。左侧栏底部、设置按钮附近会出现带文档图标的 **“生成周报”**；窄侧栏时只显示图标。

### 3. 使用

1. 点击 **“生成周报”**。
2. 在系统文件夹选择框中选择要总结的项目文件夹。
3. 新会话 **“周报 · 项目名”** 会自动打开并开始执行，完成后显示报告路径与摘要。
4. 周报保存在 `reports\<项目名-短标识>\<时间>.md`。

**首次选择某个目录只建立基线**，报告会如实写“首次选择，已建立基线”，不会把全部旧文件说成本期完成。之后修改范围内的文件，再点击一次，就会得到真正的增量周报。

## 个性化范围

编辑 `config/rules.json` 的 `excluded_names` 与 `excluded_suffixes`。它们按路径任意一层名称和文件后缀排除，默认跳过依赖目录、虚拟环境、构建产物、`.env`、秘密、私钥、大型二进制等。

每个目录的基线在 `runtime\projects\<短标识>\`，报告在 `reports\`。这两个目录被 `.gitignore` 忽略，**不要提交到 GitHub**：基线包含范围内可读文本的本地副本，报告可能包含你的项目信息。

修改排除规则后，该目录旧基线对应的范围指纹会失效。先清除该目录基线，再点击按钮重新开始：

```powershell
python tools\instant_report.py reset --project-root "D:\path\to\project" --baseline
```

## 命令行排错

日常使用只需要点按钮。以下命令用于调试或恢复：

```powershell
# 查看某目录的正式基线与待处理状态
python tools\instant_report.py status --project-root "D:\path\to\project"

# 生成待写证据（通常由按钮打开的会话自动调用）
python tools\instant_report.py prepare --project-root "D:\path\to\project"

# 报告合格后推进基线
python tools\instant_report.py finalize --project-root "D:\path\to\project" --report "D:\...\report.md"

# 某次会话失败后丢弃未完成的待处理证据，保留上次成功基线
python tools\instant_report.py reset --project-root "D:\path\to\project"

# 同时清除成功基线，下一次 prepare 将重新建立
python tools\instant_report.py reset --project-root "D:\path\to\project" --baseline
```

工具绝不会修改被总结的项目；它只读范围内文件，并只在插件自己的 `runtime\`、`reports\` 写入状态和报告。

## 文件结构

```text
weekly-agent/
├─ package.json / cordis.patch.yml       DSH bundle 清单
├─ index.js                              Host 入口（当前只负责挂载）
├─ client.js                             侧边栏按钮、原生选目录、新建并发送会话
├─ icon.svg / locale/                    插件图标与中英文显示信息
├─ config/rules.json                     默认排除规则
├─ prompts/instant-weekly.md             即时周报工作规范
├─ templates/weekly-report.md            六栏目周报模板
├─ tools/instant_report.py               按目录隔离的正式工作流
├─ tools/collect_evidence.py             快照、diff、校验核心实现
└─ runtime/ reports/                     本地运行数据（已忽略，不发布）
```

## 隐私与边界

- 工具只按路径名、文件名后缀和范围过滤，**不会识别源码正文里的所有秘密**。选择目录前请确认其中没有不宜交给模型的密钥、个人隐私、患者信息等；不放心时先收窄排除规则或改用不含敏感内容的目录。
- 第一次建立基线时，会用该目录当天已有的全部文本作为基线；它不能证明这些内容何时完成。
- 文件内容变化不等于业务需求完成、验收通过、上线或质量提升。报告只能写证据支持的事实；推断与建议必须标明。
- 快照对二进制、超大文件、被截断 diff 只提供有限元数据；本次不会运行项目、测试、构建，也不读取 Git 提交意图。
- 当前客户端脚本把 `AGENT_HOME` 默认设为 Windows 路径 `D:\deepseek_workplace\weekly-agent`；克隆到其他位置需要改这一处常量。跨平台适配尚未验证。

## 已验证

在 Windows + DSH Desktop `0.3.0-rc.5` 上实际验证：

- 插件安装并激活，侧边栏槽位出现“生成周报”按钮；
- 点击按钮打开系统文件夹选择框，选择目录后自动新建并命名周报会话，立即开始任务；
- 首次选择建立基线并生成诚实的无变化报告；
- 新增文件后再次点击，报告只列出该新增文件与其 diff，并如实说明它只是文件改动；
- 报告保存并 `finalize` 后基线推进，pending 证据被清理；
- 报告带占位符时 `finalize` 失败、基线不变；
- 两个进程并发 `prepare` 同一目录时只有一个成功；
- 取消目录选择、创建会话失败、运行失败均有安全处理。

## License

[MIT](LICENSE)
