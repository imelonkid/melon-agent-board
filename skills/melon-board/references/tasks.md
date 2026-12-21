# 任务与交接

所有命令使用同一个 Board 和数据库。任务名全库唯一。以下是示例，替换任务名、真实验收项和分工。JSON 摘要会出现在本机看板及导出快照，禁止填入原始提示、凭据、敏感路径或未获准的业务内容。

## 决策

先比较直做与拆分的代价，再确定必要角色，最后才选执行端。用 reason 说明每项委派带来的收益或直做依据，跨模块任务记录 risk 与验收范围。没有人数要求。直做示例不会启动模型。

```sh
python3 "$BOARD" task plan copy-01 <<'JSON'
{"base":0,"choice":"direct","goal":"校对一行提示","reason":"主控能直接核对文案，另行交接无收益"}
JSON
```

先判断任务和各子项的规模与风险，选 direct（主控直做）、delegate（委派）、hybrid（部分委派）或 blocked（受阻）。仅 delegate 和 hybrid 需要填写 works。每个分工引用稳定验收项。初始 base 为 0，改派前用 show 读取当前 revision，以此为 base 提交完整新计划。已结项的任务不可重开。

```sh
python3 "$BOARD" task plan example-01 <<'JSON'
{"base":0,"choice":"hybrid","goal":"核对安装说明","reason":"独立检查，主控验证命令","criteria":{"setup":"列出缺失的本机依赖"},"works":{"docs":{"owner":"Antigravity","criteria":["setup"]}}}
JSON
python3 "$BOARD" task input example-01 docs
```

input 返回该项的必要摘要。主控复核、裁剪后按角色补充获准的材料，显式执行 run。内置派发会核对 owner 中已识别的执行端名称或别名（Antigravity / agy、Claude Code / claude、Codex / codex）以及填写的 model 原始标识。与最终选择冲突会在启动前拒绝。自由文本负责人、scope 仍需主控核对，计划不能代替文件隔离或实际模型证据。direct 和 blocked 计划禁止派发。内置 run 必须先有计划，已有任务沿用当前计划，改派先更新计划。显式旧脚本和旧 code 命令保留兼容行为。

## 交接与验收

使用 run 的 stderr 所示 RUN_ID。核实读写范围、版本和测试后显式 review，不合格时用 rejected 并说明原因。handoff 的 version 对应启动时使用的计划版本。可选 artifact 指向可恢复的产物版本。接管时先检查原执行者已经停止及现有差异。交接时不要声明未验证的事实。

```sh
python3 "$BOARD" review "${RUN_ID:?需核实真实轮次}" accepted --reason "已核对读取证据及报告"
python3 "$BOARD" task handoff example-01 docs <<JSON
{"version":1,"run":"$RUN_ID","summary":"已返回依赖清单","evidence":"读取证据与报告相符","next":"主控验证安装"}
JSON
python3 "$BOARD" task show example-01
```

宿主原生子代理用 source=native，主控自行接管用 source=lead，不填写 run。计划登记前的旧轮次可用 source=historical 引用同任务和分工的真实 run。没有自动收集宿主内部轮次或用量。误将一次手工声明登记为已验证会污染报告，须逐项复核。

全部验收项通过后由主控结项。close 记录主控声明，不能替代 review。已完成的委派可用 assess 另行评分。

```sh
python3 "$BOARD" task close example-01 <<'JSON'
{"version":1,"summary":"安装说明核对完成","evidence":"主控已在隔离环境验证安装"}
JSON
python3 "$BOARD" analyze
```

close 和 assess 会异步触发本地统计，未刷新时显示 stale。用 analyze --refresh 可同步重算。统计不调用模型，不自动修改策略。
