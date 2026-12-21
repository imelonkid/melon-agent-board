# 模型分工与交叉审查

在「代理策略 → 场景模型 → 分工与模型选择」查看版本。v0 从本机委派脚本的 STAGE_MODELS 表读取。选择模型后确认保存，历史版本先恢复到草稿。版本冲突需重载。

|环节|默认负责人|复核方式|
|---|---|---|
|产品、原型、最终验收|GPT|跨模块、高风险或有争议的方案请 Gemini 挑错|
|技术设计与架构|Gemini Neon High 或 Carbon High|GPT 对照验收条件审查取舍|
|编码与修复|Gemini Neon Medium 或 High|GPT 审查差异与跑测试，按风险追加独立文本审查|
|疑难问题|GPT 接管，Gemini 提供诊断|同一问题两轮有效返工无果后，修复者不独自放行|
|独立文本审查|默认 Gemini，可改为 Claude Code|仅向千问 Token Plan 提供获准的脱敏材料|

主控选择是宿主偏好，不能更换运行中的 GPT 会话。委派使用新版 antigravity-delegate 的 --stage。显式 --model、--engine、续接与 Swarm 优先。直接使用 agy 或 claude 不经过策略。交叉审查按需发起，不自动派发额外付费任务。

## 目录与建议

看板服务启动及之后每 6 小时读取 Codex model/list、agy models 和 Claude Code 的本机编码映射。Codex 目录可能来自缓存，RPC 不可用时只读本机可见缓存。目录与别名不证明配额、后端实际路由或调用成功。专用编排和多媒体模型不进入常规编码列表。

按「AI 推荐」才调用 Claude Code 的 qwen3.8-flash，消耗千问订阅。仅传分工、模型选项及达到独立任务样本门槛的模型汇总评分，不传项目路径、提示词和代码。模型根据角色、任务复杂度和已有评分给出理由与差异，可保留现值。填入草稿可继续人工修正，确认保存才影响新委派。请求失败不切换厂商。

## Claude Code 编码

参见[三方协作](COLLABORATION.md)。small、unit、fix 分别用于低风险功能、测试和修复。统一使用 `board.py run`，这三个阶段自动进入旗舰编码与独立审核流程。选择明确可共享的现有文本文件，新增文件先由主控创建空文件。下例在看板仓库执行，--check 后的参数是主控指定的本机测试，不经过 shell 解析。

```sh
python3 board.py run --project melon-board example counter --stage small --cwd "$PWD" \
  --edit ui/model-editor.js --check node --check ui/model-editor.js <<'TASK'
只改草稿计数的文案，让用户能看到未保存的修改数量。
TASK
```

实现与审核分别有独立运行 ID。候选未通过不写回。测试失败保留已审改动供排查，不自动撤销。测试通过后主控检查差异，执行 `python3 board.py review RUN_ID accepted --reason "已核对交付物"`，验收再次校验授权文件。文件路径仅在本地库保留，材料和补丁不写入看板提示词。普通文本通道不提供受控交付能力。

## Claude Code 文本委派

需要本机 Claude Code、已配置的 ~/.zsh/conf.d/claude.zsh 和启动进程可访问的 Token Plan 环境变量。仅读取地址和凭据引用，不执行 shell 文件。调用在空临时目录下使用 bare、无工具、无会话持久化模式。此通道不读取项目、执行代码或生成媒体。需要访问文件的审查请显式使用 --engine agy。

在看板仓库运行下例会向千问发送标准输入，需先确认材料可用。运行前确认已安装 antigravity-delegate。

```sh
printf '%s\n' '请复核这一条产品约束是否可测试：保存后刷新应保留当前页。' |
  python3 board.py run example review --cwd "$PWD" --stage review --engine claude --model qwen3.8-flash
```

模型策略与超时策略同目录，使用独立的 timeouts.routes.db。自定义 --db 也会隔离模型版本。仅本机实时页面可写，离线快照只读。
