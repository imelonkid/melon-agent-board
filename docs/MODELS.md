# 委派与交叉审查

所有内置 run 示例均假设已按[任务与交接](../skills/melon-board/references/tasks.md)登记对应任务和分工。发起新任务前先评估直做是否足够。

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

需要本机 Claude Code、已配置的 ~/.zsh/conf.d/claude.zsh 和启动进程可访问的 Token Plan 环境变量。仅读取地址和凭据引用，不执行 shell 文件。调用在空临时目录下使用 bare、无工具、无会话持久化模式。此通道不读取项目、执行代码或生成媒体。需要访问文件的审查请显式使用 --engine agy。

在看板仓库运行下例会向千问发送标准输入，需先确认材料可用。运行前确认已配置本机 Claude Code。

```sh
printf '%s\n' '请复核这一条产品约束是否可测试：保存后刷新应保留当前页。' |
  python3 board.py run example review --cwd "$PWD" --stage review --engine claude --model qwen3.8-flash
```

## Codex 子会话

已授权的文本审查可运行 `python3 board.py run example-02 check --cwd . --stage review --engine codex --model "$MODEL"`，从标准输入提供裁剪后的脱敏材料。明确指定本机支持的型号。使用临时工作区、只读沙箱和受限的 CLI 功能，遇到工具事件拒绝验收。此通道不提供文件读取或写入能力证明。CLI 版本差异可能导致不兼容，失败后先检查现场，不换模型重跑。
