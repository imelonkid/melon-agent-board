# Melon Board

本地优先的多 Agent 委派看板。打开一个任务，看到谁在做什么、哪一步需要你介入，以及谁已经验收了结果。

**阶段 · 本地接入实验**　已支持显式接入 Antigravity 委派脚本和按轮验收。只读画布可切换时间轴和列表，支持任务切换、分轮验收与事件回放。[产品提案](docs/PRODUCT.md)中的接管和跨节点依赖需要额外上报。

首页展示近期指标和按任务类型计算的模型建议。历史任务可进入执行概况与执行详情。概况按轮列出 token 与评分，详情包含画布和分层时间轴。主控结项时按[评分说明](docs/SCORING.md)提交评估，使用 `python3 board.py recommend` 查看建议。需要支持 usage 的委派脚本才能采集新轮次的用量。

## 本地试用

Python 3.10+，仅使用标准库。在仓库根目录执行以下命令打开只读预览。访问终端打印的本机 URL，按 Ctrl+C 停止。

```sh
python3 board.py serve
```

画布按任务显示 Codex 和各个分工。点节点查看轮次和事件，点事件跳到对应时刻。执行耗时从启动计到提交或失败，等待验收单独显示在时间轴上。回放按本机入库时间推进，点击「回到最新」恢复跟随。对尚未结束的运行，耗时计算到当前回放位置或最近一次任务事件，无法判断进程是否仍存活。

另开终端。真实运行需要已配置的 agy 和 [antigravity-delegate](https://github.com/imelonkid/melon-skills/tree/main/skills/antigravity-delegate)。将 DELEGATE 指向可信安装的 scripts/delegate.py。此命令会向 AGY 发出真实只读任务，请仅在授权范围内运行。

```sh
python3 board.py run --save-prompt demo-01 docs "${DELEGATE:?请先指定委派脚本}" --cwd . --require-read README.md <<'TASK'
只用 read_file 阅读 README.md，概括项目阶段。禁止命令、修改和转派。
TASK
```

加上 `--save-prompt` 后，可在本机节点详情展开「委派提示词」，查看这一轮交给脚本的任务原文。正文以明文保存在本机数据库，不进快照。仅用于可留存的内容，敏感任务请移除该参数。

核对输出后，将 RUN_ID 设为 stderr 中给出的 run_id，按实际结论使用 accepted 或 rejected。

```sh
python3 board.py review "${RUN_ID:?请指定轮次}" accepted
python3 board.py snapshot > data/snapshot.html
```

快照包含库内所有任务的别名、运行 ID、时间戳、用量和评估文本，仅供本地查看。页面内嵌 Vue 3.5.46 和 MIT 声明，无需 CDN。默认数据存放在 data/events.db。别名请避免敏感信息。只记录显式接入的运行，完整边界见[事件协议](docs/EVENTS.md)。离线测试运行 `bash scripts/ci-test.sh`，不需要 agy。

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
