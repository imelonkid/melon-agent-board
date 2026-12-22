# 任务与交接

所有命令使用同一个 Board 和数据库。任务名全库唯一。以下是示例，替换任务名、真实验收项和分工。JSON 摘要会出现在本机看板及导出快照，禁止填入原始提示、凭据、敏感路径或未获准的业务内容。

## 评分计划

按[评分说明](../../../docs/DECISION.md)准备脱敏 JSON。C 技术复杂度、D 可拆分度、I 独立验收度、R 风险、P 产品与审美、T 测试需求各 0–4 分，逐项写依据。分数不确定时查证，不将缺失项填零。下例假定只授权 agy，示例文件为看板仓库内的演示数据。

```sh
python3 "$BOARD" task decide 自然生态 --allow agy < "$(dirname "$BOARD")/docs/examples/自然生态.json"
```

核对角色、依赖、受阻原因、请求模型和授权。正式任务对同一输入、同一策略及授权范围增加 `--apply` 登记。按 `task input` 获取当前分工和绑定。主控执行的工作按 lead 交接。外部分工用 run，省略阶段时从绑定读取，保留授权文件、复核和测试约束。实际派发仍须检查依赖。受阻时不可通过手工改计划静默降低审核要求。工作流名称和分工用中文，已有英文别名用 title 补中文标题。

## 手工决策

先比较直做与拆分的代价，再确定必要角色，最后才选执行端。用 reason 说明每项委派带来的收益或直做依据，跨模块任务记录 risk 与验收范围。没有人数要求。直做示例不会启动模型。

```sh
python3 "$BOARD" task plan copy-01 <<'JSON'
{"base":0,"choice":"direct","goal":"校对一行提示","reason":"主控能直接核对文案，另行交接无收益"}
JSON
```

先判断任务和各子项的规模与风险，选 direct（主控直做）、delegate（委派）、hybrid（部分委派）或 blocked（受阻）。仅 delegate 和 hybrid 需要填写 works。每个分工引用稳定验收项。初始 base 为 0，改派前用 show 读取当前 revision，以此为 base 提交完整新计划。已结项的任务不可重开。

```sh
python3 "$BOARD" task plan example-01 --manual-reason "演示手工分工" <<'JSON'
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

## 会话与恢复

先查当前计划。仅在项目和材料允许本地留存、多轮执行有收益时，给第一轮加 `--keep-session`。选项放在任务名之前。独立审查、诊断、敏感内容和 swarm 不开启。以下示例需要已登记的同名分工和千问授权，材料从标准输入传入。

```sh
python3 "$BOARD" run --keep-session example-01 plan --cwd "$PROJECT" --stage design --engine claude --model qwen4-max
# 核实结果。待复核轮次先 review，然后设置 RUN_ID 为上一轮运行 ID。
python3 "$BOARD" recovery "$RUN_ID"
python3 "$BOARD" run --recover "$RUN_ID" example-01 plan --cwd "$PROJECT" --stage design --engine claude --model qwen4-max
```

- 每次派发产生新 run。超时不会自动重启。先确认进程已停，检查差异、测试、外部副作用及剩余预算。恢复的是会话上下文，进程内未保存的工作可能丢失。
- 同一计划版本、分工、工作区、执行端、明确模型、阶段和文件范围可使用 `--recover RUN_ID`。仅从最近一轮恢复。Codex 的 design 仅接受授权文本，保留只读和禁用工具约束。Antigravity 仍需本轮读写授权。Claude Code 仍由看板执行候选校验、独立审核和测试。
- 需要写入或收到 check 建议时，核对后加 `--checked`。重申当前输入、允许范围、完整验收条件和待办。审核者没有作者的历史，不能仅写“按上轮约定修改”。
- 换模型、改派或缺少历史时，先按需更新计划，再加 `--recovery handoff --checked`，从标准输入提供脱敏成果、验证结果和剩余工作。确需全量重做时使用 `--recovery restart --checked`。两者均启动新会话，需要再次保留时加 `--keep-session`。原会话失效不会自动改派。实际由主控接管时按既有 takeover 流程登记。
- Claude Code 使用指定会话，Codex 使用指定线程，Antigravity 使用指定对话。三者不互相传递原始历史。Board 默认不存提示词，CLI 可能在本机保留原文。结项清除 Board 的续接标识，历史导入只保留轮次关系。原生 CLI 日志遵循各自的保留设置。

## 分工约束和原生执行

预览保持只读。新建手工委派或混合计划需提供 `--manual-reason`，原因随计划保存。既有手工任务可继续交接。已登记评分计划只能通过新的评分版本调整，不能降为手工计划。前置分工须完成有效交接，进行中或待审核的前置轮次会阻止启动和交接。

默认使用阶段路由。需要宿主原生子代理时，在对应候选的现有宿主阶段上增加 `"source":"native"`，预览及登记均须显式 `--allow native`。角色、阶段和模型继续由配置解析。宿主实际执行后，以 native 交接，可附以下脱敏字段，未知项省略。

```json
{"version":1,"source":"native","summary":"完成兼容检查","evidence":"测试报告已核对","execution":{"engine":"执行端上报标识","model":"实际上报模型","reason":"偏离原因或执行说明"}}
```

原生信息属于宿主声明。交接时间不代表启动时间。计划、交接和真实轮次在任务画布对照，历史缺项不推测，不补写事件或用量。任务交接页保留历次决策与证据。执行详情只回放真实轮次。
