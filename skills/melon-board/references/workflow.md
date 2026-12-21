# 验收记录操作说明

完整研发任务由 Codex 逐项记录。每个验收项有独立 ID 和私有状态文件。每次从同一项目根目录执行。脚本只推进本地记录，不能证明操作者身份、调用模型或替代审查。只有核对过真实证据才能登记结果。单次委派可省去完整研发记录，仍须先用 task plan 登记分工。

## 新建与恢复

下面以 macOS 或 Linux 为例。`BOARD` 指向本仓库的 board.py。新建时在仓库外创建仅本人可读写的目录，记录路径以便恢复。续接时给 `FLOW_DIR` 赋回原值，不再执行 `mktemp` 或 `start`。

```sh
FLOW_DIR=$(mktemp -d)
ISSUE=scroll-sync
record_check() {
  python3 "${BOARD%/*}/delegation/workflow.py" --state "$FLOW_DIR/$ISSUE.json" --issue "$ISSUE" "$@"
}
record_check start
record_check status
```

记录的是**下一步**。例如 `phase=design` 表示需要起草方案。用 `next` 选择责任人，再按 [技能说明](../SKILL.md) 的模型映射通过 `board.py run` 委派。`BOARD` 指向可信看板脚本，`TASK` 为该项目任务的唯一别名。状态中不要保存业务正文、凭据或日志。ID 采用简短稳定的字母、数字和连字符。

## 方案与实现

1. 给每个 ID 写下通过条件。向 Neon 或 Carbon 发送问题、范围及原始材料。拿到可用方案后登记 `record_check design --by neon`，若由 Carbon 起草则替换为 `carbon`。
2. Codex 修正设计、拆出 Roadmap 后执行 `record_check roadmap`。
3. 按里程碑给 Neon 明确文件范围。例如下例只允许编辑滚动逻辑和对应测试，执行前替换路径及需求。

```sh
python3 "$BOARD" run --project-root "$PWD" "$TASK" "$ISSUE" --cwd "$PWD" --stage implement \
  --edit src/scroll.ts --edit tests/scroll.test.ts <<'TASK'
按已审定的方案实现双栏滚动。滚动任一栏到底时，另一栏也应到底。
增加两栏高度不同的回归测试。汇报修改范围、测试结果和未验证内容。
TASK
```

## Claude Code 初版与返工

经授权的低风险编码用同一 `run` 入口，指定 `--stage small`、`unit` 或 `fix`、每个 `--edit` 和末尾的 `--check` 本机测试命令。仅核实真实证据后使用 `submit --by claude --rev "$REV"`。Neon 必须针对相同摘要通过 `review --by neon`，之后由 Codex 进行 accept。修订后先提交新摘要。脚本状态不能取代看板的审核证据。

## 按实际版本审查

`--rev` 用能代表实际验收内容的 40 或 64 位小写十六进制摘要。分支干净时可用 `git rev-parse 'HEAD^{tree}'`。有改动时在独立工作树中核实目标文件已全部暂存、没有遗漏未跟踪文件或未暂存修改后用 `git write-tree`。不能用时间戳、会话 ID 或未包含本次改动的旧提交。先检查差异，确认与该问题有关的代码确已变更。

1. 拿到候选版本后执行 `REV=$(git write-tree)`，然后 `record_check submit --by neon --rev "$REV"`。
2. Codex 独立审查。通过才执行 `record_check review --by codex --rev "$REV" --verdict pass`。失败改用 `fail` 并停止该版本的后续步骤。
3. 审查通过后由 Codex 验证产品。运行目标功能，记录实际证据。按结果执行 `record_check accept --by codex --rev "$REV" --verdict pass` 或将结论改成 `fail`。证据不足时先补证据，不要猜测通过或失败。

| 当前状态 | 后续处理 |
|---|---|
| rework | 初版失败时 `retries=0`。发送复现步骤给 Neon，使用 `--stage rework`。核对修复后用新摘要重新 submit、review、accept。一次修改最多计一次失败 |
| escalate | 两次返工失败。Codex 分析失败原因并接手修复，用 `submit --by codex --rev "$REV"` 提交。Carbon 仅提供可选只读诊断。必须交 Neon 独立复审 |
| review | 作者为 Codex 或 Claude Code 时必须先委派 Neon High 独立复审，用 `review --by neon` 登记。其余作者由 Codex 审查 |
| replan | 升级后仍失败。保留记录，回到方案评审并说明卡点。禁止自动重开本轮 |
| ready | 两关都已通过。若随后发生修改，用 `recheck --by 作者 --rev 新摘要` 登记，重新审查并验收。这里填写新版的实际作者。若 Codex 参与编码，填 `codex` 并交给 Neon 复审 |

**遇到超时、拒绝或空改动时**，先执行 `record_check status` 并检查差异。受阻操作不产生新版本，不登记 `fail`。同一问题始终复用原 ID 和文件。若问题已拆分并行修复，最终整合版本也要核验。

## 提交前核对

对每个验收项执行 `record_check status --rev "$(git write-tree)"`。任一命令非零退出就停止提交并查原因。全部通过后，确认用户授权，核对提交的文件树与验收摘要一致，再提交 PR、跟踪 CI 并汇报。合并与发布需要另外授权。
