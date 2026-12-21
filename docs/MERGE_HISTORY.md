# 选择与合并本机历史

默认历史库跟随 `board.py` 所在目录，切换工作树后可能看到空看板。只查看某一份历史时无需合并。对旧库执行 `board.py` 可能补建新表，建议先用下面的工具生成副本再查看。该工具只使用标准库，不发起任何模型调用。

## 先确定范围

1. 记录当前提交 `git rev-parse HEAD`、技能指向 `ls -ld "${CODEX_HOME:-$HOME/.codex}/skills/melon-board"` 和当前启动命令中的 `--db`。没有指定时默认读取本工作树下的 `data/events.db`。
2. 每个来源显式指定一个不含敏感信息的简称和数据库路径。只选择可信的本地历史库。不要加入策略库、线上数据、其他项目日志或未获准纳入日常统计的试点库。
3. 默认只在内存中预演。以下例子先检查当前库。已设置 `OTHER_DB` 后可加入另一份库，路径含空格时也能使用。

```sh
python3 merge_history.py --source local=data/events.db
python3 merge_history.py --source local=data/events.db --source "other=${OTHER_DB:?指定另一份历史库}"
```

结果包含各来源任务数、事件数、首次加入的事件数 `new_events`、其他表新增行数 `added` 和去重后合计。完全相同的副本应显示零新增事件和空的新增表清单。不同来源会在新库的 `history_origins(source,task)` 中留下归属。预演结果中的 `policy` 表示用**当前工作树**直接打开该路径时匹配默认策略还是隔离策略，不代表历史执行采用的策略。

## 验证与切换

**先停止向所有来源写入**。SQLite 备份保证单库的一致性，无法让多个活跃来源在同一时刻冻结。把原库留在原处，再次核对预演结果。只有通过 `--output` 指定全新文件后才会写出。以下以两个已选库为例。

```sh
target="$HOME/.local/share/melon-board/events.db"
python3 merge_history.py --source local=data/events.db --source "other=${OTHER_DB:?指定另一份历史库}" --output "$target" &&
  python3 board.py --db "$target" serve
```

- 目标已存在时停止，不会覆盖。使用另一个新文件进行增量复核或重新演练。目标目录所在文件系统需支持硬链接。新库仅限当前用户读写，但可能包含原库已保存的明文提示和本机路径，不要上传。
- 核对项目、任务数、人工补注、交接、报告和执行详情，确认所有选入的试点都允许计入统计。试点只做验证时应单独输出到测试库。查看来源可执行 `sqlite3 -readonly "$target" 'SELECT source,count(*) FROM history_origins GROUP BY source'`，同一任务可能来自多个副本。
- 使用 `--db "$target"` 后，时限和路由策略分别来自同目录下的 `events.timeouts.db` 和 `events.timeouts.routes.db`。默认库仍使用 `~/.config/melon-board/timeouts.db` 及 `timeouts.routes.db`。工具不迁移策略，不切换技能或默认入口。切换前核对配置，之后在 serve、run、task、review、analyze 等命令中始终使用相同的 `--db`。
- 回退时停止新写入，单独保存目标库及切换后新增的数据，恢复原入口与原库。若原库未再写入，仍是切换前完整的回退点。禁止直接复制覆盖任一端。

## 合并规则

- 按输入顺序读取。任务名全库唯一，重合任务必须有相同的有序事件流，包括分工、运行编号、类型、工具、时间和重复次数。不同任务不得共用运行编号。历史长短不一致也会中止，先人工核对，再挑选完整版本重跑。
- 重排事件序号并同步评分、水位和事件附表。交接、规则和历史优化报告的局部自增编号重新生成，按完整内容及出现次数去重。相同主键的内容冲突、缺少引用或未知表结构均需先处理。报告沿用原文，派生分析在新库中重算。
- 已有运行控制写入 `archived_controls`，不会进入运行时命令队列。工具不会恢复运行中的任务。目标通过完整性检查后才发布。
