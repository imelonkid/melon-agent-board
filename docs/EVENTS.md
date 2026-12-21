# 本地委派事件协议 v0.1（实验）

## 责任与接入

宿主用 `task plan` 登记决策后，选择任务和分工别名，调用 `board.py run TASK WORK --cwd DIR --stage STAGE`。看板选择内置执行器。普通任务启动一次执行器，受控编码按作者与审核者分别登记轮次。兼容旧命令时，显式传入脚本路径仍然只转发参数，不会自动写回补丁。委派脚本负责权限模式、会话匹配、必读文件、工具完成检查及退出。观察器默认仅消费其逐行 JSON，不解析宿主私有记录。主控收到原始 stdout，在原环境核实材料后按 run ID 显式调用 review。该动作是本机操作者声明，没有独立身份认证。

## 分工与业务事件

计划、交接、结项及分析报告使用独立表。登记过计划的任务在启动事务内记录 run 与计划版本的关联。拒绝直做、受阻、已关闭及未列入计划的分工。采集库打不开时不启动进程。显式旧脚本仍走原协议。Codex 的 run_routes 保存可核实的请求模型和线程标识，selected_model 缺失时不参与模型排名。

内置派发在启动事务中写入 `run_resolutions`，按 run 保存计划负责人、计划模型、执行端、请求模型、阶段、能力需求、模型策略版本和选择原因。独立 Codex 子会话使用显式模型，策略版本为空。Antigravity 初始化成功后补记 observed 通道模型。缺少通道回报时，不以请求值推断实际模型。超时档位和版本另见本轮 timeout 事件。

## 本地记录

| SQLite 列 | 语义 |
| --- | --- |
| seq | 库内递增事件序号。执行轮次按首次记录排序，迟到的旧轮次验收只更新旧记录 |
| task | 全库内唯一任务别名，由调用方指定。不要在不同项目复用 |
| work | 任务内稳定的分工别名。补查用同名，新分工另取别名 |
| run | 每次调用生成独立 UUID，与 CLI 会话无关 |
| at | 本机写入 UTC 时间，毫秒精度 |
| kind | 下表中的状态事件 |
| tool | 仅保留 read_file、list_dir、grep_search，其他为空 |

| 事件 | 触发条件 |
| --- | --- |
| start | 准备启动子进程 |
| init / step | 收到 init / step_update。步骤记录不代表工具成功 |
| submitted | 已初始化，脚本 result 同时为 SUCCESS、exit_code 0、待复核，且进程正常退出 |
| failed | 启动异常、进程非零、明确 error 或 result 未通过 |
| unknown | 正常退出但缺失结果 |
| accepted / rejected | 对 submitted 显式验收，只可写一次。再次执行创建新 run |

可选字段 `selected_model` 仅记录 CLI 向后端提交的模型标签。它随该轮 submitted / failed 事件写入 model_choices 表，以 seq 关联。回放仅在该事件后展示。旧版、缺失或冲突时显示未记录，不使用默认配置补全。服务端实际路由未核实。

每条事件单独提交。按 task → work → run 展示，最后启动的轮次决定分工当前状态。并发子任务需使用不同 work。实时画布每秒从同源 GET /events 读取全量 JSON 记录，比较响应内容以识别新增事件和结项评价。离线快照内嵌同一份数据，不发请求。主控节点表示已知调用路径，每个 run 独立显示一个子节点和一条连线，R1、R2 表示同一 work 内的运行顺序。没有接管、依赖或关闭事件时不绘制相关关系。重新打开页面可恢复已入库历史。进程被强杀或数据库写入中断时可能只剩最后一次观察，不能由此判断实际存活。当前没有断点补采、源事件去重和多机合并。

最终事件的 usage 只接收 input_tokens、output_tokens、thinking_tokens、cache_read_tokens 和 total_tokens 非负安全整数，以 seq 关联。/events 返回 runs 和 rankings，对任务的当前 assessment 附在该任务第一轮记录上。详见[评分规则](SCORING.md)。

## 标题与信号

创建任务时可直接使用简短中文别名。已有别名可单独设置显示标题，例如：

```sh
python3 board.py title foldfall-level-02-polish 逆时钟塔优化 art-assets 场景美术制作
python3 board.py title foldfall-level-02-polish 逆时钟塔优化 gameplay 跳跃与碰撞优化
```

显示标题为 1–10 个字符，至少包含一个汉字。轮次前缀单独显示。任务标题和分工标题以 taskTitle、workTitle 随运行记录返回。改名不改变 task、work、run 或验收记录，同一分工的重试共享标题。请使用可公开展示的文字。

每条连线独立读取回放时刻可见的最后一个事件。init 和 step 从主控流向 agy，submitted 从 agy 返回主控，直至验收结论出现。该区间包含排队等待复核的时间，无法判断主控是否正在阅读。其他状态保持静止。

## 轮次原因

节点详情按事件序号展示说明。脚本未完成时只提取已知分类和次数，原始错误及路径不入库。主控退回时使用 `python3 board.py review RUN_ID rejected --reason "脱敏说明"`。旧的 failed 或 rejected 轮次可用 `python3 board.py explain RUN_ID "脱敏说明"` 补录一次，状态、评分与事件时间不变。说明会进入本地页面和快照，请仅写可展示的短句。

## 委派提示词

`board.py run --save-prompt TASK WORK --cwd DIR --stage review ...` 会按 run 将交给委派脚本的 UTF-8 标准输入原样保存在本机 run_prompts 表。每次重试独立保存，不含脚本另行拼接的规则。未启用时保留原有标准输入转发方式。留存前请移除敏感内容，正文未经自动脱敏。

本机节点详情展开时通过同源 GET /prompt/RUN_ID 单独读取，需带 X-Board-Prompt: 1 请求头。未留存返回 JSON null。正文不参与评分或诊断，不进入首页数据、/events 或离线快照。同一台机器上的其他进程仍可能读取数据库或本地接口。

## 数据边界

数据库默认位于被 Git 忽略的 data 目录。任务与分工仅填不敏感别名。CLI 原始回答、路径、会话 ID 和工具参数不入库。原始 stdout 仍交给调用者，不应重定向到公开材料。采集失败写 stderr，正常子进程的输出和退出码继续透传。预览仅绑定本机回环地址，本机其他进程可能读取，无跨用户鉴权。

## 后续协议（尚未实现）

宿主提供 agent_id 和 parent_agent_id 表示可验证的委派关系。当前视图仅标注已知调用路径，不能用分工别名推断真实实例数。

- 返工需记录前序 run、验收事件与新 run 的关联。用 `run --recover RUN_ID` 引用原轮次。内置执行器不接受外部会话 ID。
- `run_sessions` 保存恢复动作、原因、来源和本机续接标识。绑定与启动事件同事务提交。仅在执行端确认会话后允许后续续接。历史导入、结项和快照不保留可用的续接标识。手工改派、原轮次失败和接管各自留痕。
- 接管需记录交出与接手的执行实例、工作项和新 run。主控亲自修复可复用主控实例 ID。
- 退回上游需明确给出失效依赖，单独记录阻塞、重新验证和解除阻塞。回退工作流不触发代码回滚。
- 自验、独立复核、任务关闭需要单独的来源和事件。不能从文本相似度或成功退出自动推导。

项目归属按 task 保存在 task_projects，显示名按 project 保存在 project_titles。快照与事件查询可附带 project 和 projectTitle。takeovers 以 run 为键记录主控确认交付的时间与原因，输出为 takeover.at 和 takeover.reason。它不追加代理事件，不改变验收率，回放时不提前展示交付说明。

### 单轮时限

新委派脚本在 init、step_update 和 result 附带 timeout。idle_seconds 为无有效进展时限，max_seconds 为本轮硬上限，deadline_seconds 为截至该事件的相对截止秒数（从本轮启动起算，向上取整）。三者相等时为固定时限。超时原因 reason 可为 idle 或 limit。新增 timeout_update 以 step 入库，保留 profile、version、grace_seconds、grace_used、extra_seconds、controllable；人工停止的 reason 为 stopped。看板按事件序号写入 event_timeouts。历史回放只读取游标以前的记录，未上报时不按实际耗时反推。

## 进度与故障

event_diagnostics 按 seq 追加阶段和分类。阶段 starting、reading、tool、waiting、responding 对应已观察到的动作。等待响应不能证明模型正在推理。timeout.mode 区分 fixed 与 dynamic。有效进展可延长静默窗口，宽限最多一次，总上限只能由明确的人工加时提高，人工加时后的总时限不得超过 24 小时。

失败优先以时限控制的 idle、limit、stopped 分类，再使用执行端的白名单错误码。协议、认证、权限、启动、模型不符、缺失证据和执行异常单独统计。审核受阻与写回失败保留 rejected 事件及受阻原因，排除作者质量分。审核者交付了匹配版本和依据的有效否决时，审核轮通过，补丁轮否决且不写回。未知原因不猜测。经核实后可用 `python3 board.py classify RUN_ID protocol --reason "脱敏依据"` 为未知失败追加一次人工分类，旧事件和原因保留，已明确分类不可覆盖。

同一任务、同一计划版本、同一分工在失败或否决后重新启动，且原轮次未接管时，以 retryOf 关联前一轮。并行运行、跨版本或之后才到达的旧轮次结论不建立关联。重试通过保留原失败。
