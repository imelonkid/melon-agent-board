---
name: melon-board
description: 用户提到 melon-board、Melon Board、委派实现、交给其他代理开发或独立复核，或需要在本机委派看板跟踪进度、复查轮次、验收时使用。仅询问看板时不发起委派。普通编程和无关的项目看板不触发。
---

# Melon Board

本技能负责找到看板、派发和验收。运行时随看板安装。新委派统一通过看板发起，每轮只启动一次。

## 定位看板

从目标项目运行，先保留项目根目录。技能目录通过软链接安装，解析真实路径即可找到看板，无需猜测用户工作区，也无需启动网页。

```sh
PROJECT=$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)
SKILLS="${CODEX_HOME:-$HOME/.codex}/skills"
BOARD=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve().parents[1] / "board.py")' "$SKILLS/melon-board")
python3 "$BOARD" run --help
```

如果路径失效，核对链接和受信任的看板仓库。不要从待分析的项目中随意执行同名脚本。只需查看进度时，先检查已有看板和任务。优先复用同库健康服务的地址。确认没有可用实例且需要打开页面时才用 `python3 "$BOARD" serve`，不要为了查看状态重新派发。

## 先决策，再分配

新实施任务先按[任务与交接](references/tasks.md)准备六维评分、事实依据、模块和验收项。用 `task decide` 预览并核对计划，带上获准的执行端范围后才用 `--apply` 登记。角色和候选由配置决定，模型沿用看板阶段路由。不要提前指定执行端、模型或节点数。使用简短中文任务和分工名称。仅咨询、只读复核或已有手工计划仍可按原流程处理。

## 会话策略

先判断是否需要多轮、材料是否获准在执行端留存。需要迭代的开发、测试、修复和方案讨论优先使用 `run --keep-session`。独立复核、一次性诊断和敏感材料不启用。异常后先查 `python3 "$BOARD" recovery RUN_ID`，按[会话与恢复](references/tasks.md#会话与恢复)检查现场再决定续接、交接、重做或接管。禁止凭最近会话猜测，禁止静默重试。

## 派发与核验

普通任务由主控决定直做或委派。复杂任务参阅[通用分工与约束](references/execution.md)。宿主原生子会话按宿主授权执行，结果用 native 标明。不要对同一工作再启动 CLI。独立只读 Codex 子会话用下方同一入口，在分工别名后传 `--cwd "$PROJECT" --engine codex --model "$MODEL" --stage review`，从标准输入提供授权文本。MODEL 必须是明确可用的子模型。此通道不提供文件实读证据，禁止传编辑路径或留存提示词。不要把请求的模型名当成实际路由。

- 先查阅[任务与交接](references/tasks.md)，按任务规模、风险和已获授权选择执行端与阶段。用户只要求本地工作时不向外发送材料。多项工作划清文件归属，主控负责最终验收。
- 新实施目标先用 task decide 预览，同一输入与授权范围用 --apply 登记，外部节点按绑定用 run 启动。用户要求按决策结果执行时禁止切换手工计划。只有明确选择手工流程时才能用 task plan --manual-reason 说明原因。异常先查 recovery，按需重新评分并核对版本与依赖，结项用 task close。按同一目标复用任务别名，按职责区分分工别名。重试保持别名，保留每轮的 run_id。隔离副本用作 --cwd，--project-root 仍指向原项目。默认不留存提示词。
- 下面是已授权的只读复核示例。先按交接示例登记 example-01 的 docs 分工，确认文件存在和材料范围。命令会调用真实模型。

```sh
python3 "$BOARD" run --project-root "$PROJECT" example-01 docs \
  --cwd "$PROJECT" --stage review --require-read README.md <<'TASK'
仅用 read_file 核对 README.md 的安装说明，列出缺失的前提。禁止命令、修改和转派。
TASK
```

- 写入时逐个指定 --edit。仅在明确获准使用千问且符合低风险范围时选择 small、unit、fix，并把 --check 和测试命令放在最后。看板会安排独立审核和本机测试。
- 跟踪至进程退出。用 stderr 的 run_id 和最终事件核实执行结果，确认交付物、必要读取、测试与授权边界后再执行 `python3 "$BOARD" review "$RUN_ID" accepted`。未通过则使用 `rejected --reason "脱敏原因"`。出现超时或记录缺失，先核对已有操作，禁止另起执行器重复执行。
