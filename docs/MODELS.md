# 委派与交叉审查

所有内置 run 示例均假设已按[任务与交接](../skills/melon-board/references/tasks.md)登记对应任务和分工。发起新任务前先评估直做是否足够。

## 生效策略与变更记录

启动 `python3 board.py serve` 后进入「代理策略」。模型目录来自本机 CLI 及本地缓存和映射，目录可见不保证当前账号有额度。打开看板或修改策略不会发起模型任务。草稿确认后才影响后续轮次。切换策略页签会保留当前草稿，离开策略页前请先保存。离线快照不能写入。

- **选择顺序**　兼容的显式参数优先。显式指定执行端、模型或 swarm 时跳过阶段覆盖。续接会校验当前解析的模型与原轮次是否一致。其他轮次按已保存的阶段配置选择，未配置的阶段继承内置默认值。产品、原型、接管和验收是主控偏好，不切换当前宿主模型。独立 Codex 复核须显式指定执行端和模型。
- **计划约束**　内置派发将已识别的执行端名称或别名（Antigravity / agy、Claude Code / claude、Codex / codex）和填写的 `model` 原始标识视为硬约束。不要填展示名。其他负责人描述只供人工核对。冲突时在启动前拒绝执行，请核实参数或更新计划。原有文件读取、授权编辑和受控审核限制始终有效。
- **设置与回滚**　模型历史可恢复到草稿并保存为新版本。旧完整快照仍可读取，新保存只记录偏离默认值的选择。超时设置以分钟为单位，含空闲、总时限与一次宽限，在变更历史中确认回滚也会生成新版本。多个窗口同时编辑时，过期写入会被拒绝。显式固定时限不受动态档位影响。
- **存储与隔离**　默认使用 `~/.config/melon-board/timeouts.db` 和 `~/.config/melon-board/timeouts.routes.db`。指定独立的 `--db sample.db` 时分别读取同目录的 `sample.timeouts.db` 和 `sample.timeouts.routes.db`。每轮请求模型和通道回报在节点详情中分列。CLI 回报不能证明服务端内部路由。

## Claude Code 编码

small、unit、fix 分别用于低风险功能、测试和修复。统一使用 `board.py run`，这三个阶段自动进入旗舰编码与独立审核流程。选择明确可共享的现有文本文件，新增文件先由主控创建空文件。下例在看板仓库执行，--check 后的参数是主控指定的本机测试，不经过 shell 解析。

```sh
python3 board.py run --project melon-board example counter --stage small --cwd "$PWD" \
  --edit ui/canvas.js --check node --check ui/canvas.js <<'TASK'
只改任务列表空状态的提示文案，提醒用户先发起委派。
TASK
```

实现与审核分别有独立运行 ID。候选未通过不写回。测试失败保留已审改动供排查，不自动撤销。测试通过后主控检查差异，执行 `python3 board.py review RUN_ID accepted --reason "已核对交付物"`，验收再次校验授权文件。文件路径仅在本地库保留，材料和补丁不写入看板提示词。普通文本通道不提供受控交付能力。

## Claude Code 文本委派

需要本机 Claude Code、已配置的 ~/.zsh/conf.d/claude.zsh 和启动进程可访问的 Token Plan 环境变量。仅读取地址和凭据引用，不执行 shell 文件。调用使用空目录、bare 和禁用工具模式。独立审查禁用持久化。多轮设计或受控编码经授权可选 [会话与恢复](../skills/melon-board/references/tasks.md#会话与恢复)。此通道不读取项目、执行代码或生成媒体。需要访问文件的审查请显式使用 --engine agy。

在看板仓库运行下例会向千问发送标准输入，需先确认材料可用。运行前确认已配置本机 Claude Code。

```sh
printf '%s\n' '请复核这一条产品约束是否可测试：保存后刷新应保留当前页。' |
  python3 board.py run example review --cwd "$PWD" --stage review --engine claude --model qwen3.8-flash
```

## Codex 子会话

多轮只读方案讨论可用 `--stage design` 和看板选项 `--keep-session`。已授权的文本审查可运行 `python3 board.py run example-02 check --cwd . --stage review --engine codex --model "$MODEL"`，从标准输入提供裁剪后的脱敏材料。明确指定本机支持的型号。使用临时工作区、只读沙箱和受限的 CLI 功能，遇到工具事件拒绝验收。此通道不提供文件读取或写入能力证明。CLI 版本差异可能导致不兼容，失败后先检查现场，不换模型重跑。
