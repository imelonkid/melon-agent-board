# Melon Board

本地优先的多 Agent 委派看板。打开一个任务，看到谁在做什么、哪一步需要你介入，以及谁已经验收了结果。

**本地协作试点**　内置 Antigravity、Claude Code、Codex 只读子会话适配器，支持主控决策、版本化任务文档、交接、独立验收与本地异步分析。详见[架构提案与实施边界](docs/DELEGATION_ARCHITECTURE.md)。

首页展示近期指标和按任务类型计算的模型建议。历史任务可进入执行概况与执行详情。概况按轮列出 token 与评分，详情包含画布和分层时间轴。主控结项时按[评分说明](docs/SCORING.md)提交评估，使用 `python3 board.py recommend` 查看建议。需要支持 usage 的委派脚本才能采集新轮次的用量。

## 从评分生成委派计划

主控给出评分、依据和验收项。纯规则先选择工作流与逻辑职责，绑定时才读取现有阶段路由。下例只预览，不调用模型。

```sh
python3 board.py task decide 自然生态 --allow agy < docs/examples/自然生态.json
```

查看[评分与角色配置](docs/DECISION.md)了解自定义策略、授权、登记和验证。原有手工计划继续可用。

## 在 Codex 中发现看板

先将完整仓库保存在可信的长期目录。在仓库根目录执行下方命令。无需额外安装 antigravity-delegate，按需准备对应的 CLI 和已授权的账户。

```sh
skills="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills"
if [ ! -e "$skills/melon-board" ] && [ ! -L "$skills/melon-board" ]; then
  ln -s "$(pwd -P)/skills/melon-board" "$skills/melon-board"
fi
```

新会话可用 `$melon-board`，也可以直接说“使用 Melon Board 委派实现”。技能沿软链接找到本仓库内的 `board.py`，请保留完整仓库。仅查看进度不会发起新任务。

## 会话与异常恢复

通过 `run --keep-session` 为获准保留材料的分工开启多轮会话。中断后先用 `python3 board.py recovery RUN_ID` 查看建议。主控检查产物后，用 `run --recover RUN_ID` 续接。每轮独立验收，结项清除看板保存的会话标识。详见[恢复流程与数据边界](skills/melon-board/references/tasks.md#会话与恢复)。

## 本地试用

Python 3.10+，仅使用标准库。在仓库根目录执行以下命令打开本地看板，在「代理策略」中查看或编辑[模型与时限设置](docs/MODELS.md)。导出的快照只读。访问终端打印的本机 URL，按 Ctrl+C 停止。

```sh
python3 board.py serve
```

画布按任务显示 Codex 和各个分工。点节点查看轮次和事件，点事件跳到对应时刻。执行耗时从启动计到提交或失败，等待验收单独显示在时间轴上。回放按本机入库时间推进，点击「回到最新」恢复跟随。对尚未结束的运行，耗时计算到当前回放位置或最近一次任务事件，无法判断进程是否仍存活。

真实委派统一从 `board.py run` 启动，无需先开网页。新任务先按[任务与交接示例](skills/melon-board/references/tasks.md)登记计划。下例调用已配置的 agy，先核实文件和授权。

```sh
python3 board.py task plan demo-01 --manual-reason "演示只读委派" <<'JSON'
{"base":0,"choice":"delegate","goal":"复核项目阶段","reason":"需要独立读取证据","criteria":{"read":"核对说明"},"works":{"docs":{"owner":"Antigravity","criteria":["read"]}}}
JSON
python3 board.py run demo-01 docs --cwd . --stage review --require-read README.md <<'TASK'
只用 read_file 阅读 README.md，概括项目阶段。禁止命令、修改和转派。
TASK
```

`run` 后先写看板选项，再写任务和分工别名，最后是执行参数。隔离工作区用 `run --project-root 原项目目录` 指定项目归属。内置执行器会检查当前计划和分工。默认按进展动态续期，显式 `--timeout` 固定时限。节点可查看失败分类、重试和接管。详见[事件协议](docs/EVENTS.md)。`small`、`unit`、`fix` 必须显式授权文件并在最后传入本机测试命令，详见[受控编码](docs/MODELS.md)。旧的 `code` 命令及显式传入脚本路径的 `run` 保持原语义，仅供兼容。不要重复启动执行器。

普通委派在任务别名前加上 `--save-prompt` 后，可在本机节点详情展开「委派提示词」，查看这一轮交给脚本的任务原文。正文以明文保存在本机数据库，不进快照。仅用于可留存的内容，敏感任务请移除该参数。

核对输出后，将 RUN_ID 设为 stderr 中给出的 run_id，按实际结论使用 accepted 或 rejected。

```sh
python3 board.py review "${RUN_ID:?请指定轮次}" accepted
python3 board.py snapshot > data/snapshot.html
```

快照包含库内所有任务的别名、运行 ID、时间戳、用量和评估文本，仅供本地查看。页面内嵌 Vue 3.5.46 和 MIT 声明，无需 CDN。默认数据存放在 data/events.db。别名请避免敏感信息。只记录显式接入的运行，完整边界见[事件协议](docs/EVENTS.md)。离线测试运行 `bash scripts/ci-test.sh`，不需要 agy。

切换工作树后找不到历史时，可用 `python3 merge_history.py --source local=data/events.db` 在内存中预演并核对记录数。合并多个来源、显式选择固定库路径及回退步骤见[本机历史迁移](docs/MERGE_HISTORY.md)。

## 一次并行检查

假设你让主控同时检查文档、安装范围和卸载说明。24 秒后，任务页可能呈现以下状态（模拟数据）。

| 实例 | 分工 | 状态 | 最近证据 | 下一步 |
| --- | --- | --- | --- | --- |
| Codex | 主控 | 协调中 | 已派出 3 项 | 处理 C 的缺口 |
| Antigravity A | 文档 | 待复核 | 脚本校验通过 | 主控核对结论 |
| Antigravity B | 安装范围 | 执行中 | 刚读完 README | 等待结果 |
| Antigravity C | 卸载说明 | 未完成 | 缺少指定读取记录 | 回到宿主补查 |

一次工具调用结束，不能证明整个任务完成。计划让每个状态都能展开查看对应事件，并在采集缺失时标明可见范围。

## 参与设计

欢迎在 [Issues](https://github.com/imelonkid/melon-board/issues) 描述你使用的宿主、委派方式，以及在哪一步看不清进度。请用虚构示例，避免上传真实对话、文件路径或日志。

[MIT License](LICENSE)

## 任务画布

在任务中心打开已登记的计划即可查看分工、依赖、交接及计划和实际执行的差异。尚未派发和仅有原生交接的任务也可以查看。已有真实轮次时，可进入执行详情回放。旧任务无需迁移。[评分与原生执行说明](docs/DECISION.md)
