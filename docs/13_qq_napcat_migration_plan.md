# 13. QQ Only NapCat 迁移方案 v2.1

本文档给出将 `astrbot_plugin_qq_group_daily_analysis` 从 AstrBot 插件迁移为 QQ-only、NapCat 驱动、配置文件驱动的独立程序的完整方案。

v2 相比上一版的关键调整：

- LLM 方案从“自封装 OpenAI 兼容客户端”调整为“官方 `openai` Python 库”。
- 新实现默认使用 `AsyncOpenAI` + `Responses API`。
- 最小闭环阶段不再隐含依赖 LLM；可以通过 `NoopAnalysisProvider` 或临时禁用语义分析先跑通文本链路。
- 明确调度时区、OpenAI SDK retry 策略与 `aiohttp` 异步后端接入方式。

v2.1 在 v2 基础上进一步补强了几个直接影响实施节奏的约束：

- Phase 1 保留 `ConfigManager` 现有 public getter 接口，优先替换底层加载来源与归一化逻辑，避免“改配置接口”与“改运行时链路”相互耦合。
- 明确 Prompt 配置策略：`[prompts]` 可以省略，但实现层必须提供内置默认 Prompt，不能因为缺少配置就让 analyzer 返回空 Prompt。
- 明确本地渲染器不是只替换 `ReportGenerator`，还要同时覆盖 `ReportDispatcher` 与 `RetryManager` 当前依赖的 `html_render` 契约。
- 准备阶段按当前仓库现状调整：`napcat-sdk`、`apscheduler`、`aiohttp`、`playwright` 已在依赖中，首要新增依赖是官方 `openai` 包。

## 1. 目标与边界

### 1.1 目标形态

- 仅支持 QQ 群聊。
- 运行时基于 `napcat-sdk`，对接 NapCat / OneBot v11。
- 使用本地配置文件，不再依赖 AstrBot WebUI。
- LLM 调用基于官方 `openai` Python 库，默认使用 `Responses API`。
- 保留现有分析核心、报告模板、自动分析、增量分析能力。
- 使用 Python `3.14`。

### 1.2 不再追求的目标

- 不再兼容 AstrBot 插件生命周期。
- 不再兼容 Telegram / Discord / 多平台共存。
- 不再提供 AstrBot 风格的群内配置命令。
- 不再依赖 AstrBot 的 LLM Provider、KV 存储、定时器、HTML 渲染器。

### 1.3 迁移完成态的判断标准

- `uv run python run.py` 可以启动机器人。
- 能连接 NapCat，并接收 QQ 群消息。
- 在群内执行 `/群分析 [天数]` 能生成并发送报告。
- 自动分析与增量分析可以按配置触发。
- 所有配置通过本地配置文件生效。
- 历史摘要、增量批次、去重状态可持久化到本地存储。

## 2. 原版能力盘点与迁移决策

本节按“保留 / 移除 / 形态改变但保留结果”分类，尽量覆盖原版所有面向用户和运行时的重要能力。

### 2.1 平台与宿主

#### 保留

- QQ OneBot 消息历史拉取。
- QQ 文本、图片、文件发送。
- QQ 群信息、群成员信息、用户头像获取。
- QQ 群文件上传、群相册上传。

#### 移除

- AstrBot 插件宿主。
- AstrBot 生命周期钩子与事件装饰器。
- Telegram 支持。
- Discord 支持。
- 多平台自动发现、多平台路由、多平台插件启用检测。
- Telegram 模板预览回调和 Telegram 话题回退逻辑。

#### 形态改变但保留结果

- 原版通过 `main.py` 组装所有组件；迁移后改为独立程序入口 `run.py` + `src/runtime/`。
- 原版通过 AstrBot Event 驱动；迁移后改为 NapCat 事件循环驱动。

### 2.2 聊天命令

#### 保留

- `/群分析 [天数]`
- 该命令默认仍保持“仅群主 / 管理员可触发”的产品语义。

#### 移除

- `/设置格式`
- `/设置模板`
- `/查看模板`
- `/安装PDF`
- `/分析设置 enable`
- `/分析设置 disable`
- `/分析设置 status`
- `/分析设置 reload`
- `/分析设置 test`
- `/分析设置 incremental_debug`
- `/增量状态`

#### 形态改变但保留结果

- 原版通过聊天命令修改配置。
- 迁移后这些能力改为编辑配置文件和查看日志，不再在群内交互。
- 原版通过 AstrBot 权限装饰器限制 `/群分析`。
- 迁移后在 NapCat 路由层基于 `GroupMessageEvent.sender.role` 执行权限判断，默认允许 `owner` / `admin`。

### 2.3 分析能力

#### 保留

- 群聊统计数据计算。
- 活跃度分析。
- 热门话题提取。
- 用户画像 / 用户称号分析。
- 金句 / 圣经识别。
- 消息清洗、命令消息过滤、Bot 自身消息过滤。
- 表情统计、活跃时段统计、小时分布统计。
- Token 消耗统计。

#### 移除

- 无。

#### 形态改变但保留结果

- 原版通过 AstrBot Provider 进行 LLM 调用。
- 迁移后通过显式配置的官方 `openai` Python 库调用 LLM。

### 2.4 报告与模板

#### 保留

- 文本报告。
- 图片报告。
- PDF 报告。
- 图片发送失败后文本回退。
- 图片发送失败后的重试队列。
- 图片发送超时后的“真相检查”。
- 报告 Trace Caption。
- 头像、昵称富化。
- 用户卡片展示。
- 活跃度图表。
- 内置模板：
  - `simple`
  - `format`
  - `hack`
  - `retro_futurism`
  - `scrapbook`
  - `spring_festival`

#### 移除

- 群内模板预览消息链路。
- Telegram 专用模板预览交互。

#### 形态改变但保留结果

- 原版依赖 AstrBot 的 `html_render`。
- 迁移后改为本地 Playwright 渲染器。

### 2.5 自动分析与增量分析

#### 保留

- 传统模式的定时全量分析。
- 增量分析模式。
- 滑动窗口聚合。
- 增量批次独立持久化。
- 增量最终报告。
- 最后分析消息时间戳去重。
- 批次过期清理。
- 调度任务并发限制。
- 调度任务交错执行。
- 单群锁，避免重复执行。
- 自动分析消息数阈值判断。
- 增量分析消息数阈值判断。
- 增量立即报告调试模式。

#### 移除

- 群内查看增量状态的命令入口。
- 群内触发自动分析测试的命令入口。

#### 形态改变但保留结果

- 原版依赖 AstrBot `cron_manager.scheduler`。
- 迁移后使用 `APScheduler` 的 `AsyncIOScheduler`。

### 2.6 配置与持久化

#### 保留

- 输出格式配置。
- 模板配置。
- 分析天数、最大消息数、最小消息阈值。
- 自动分析开关与时间点。
- 白名单 / 黑名单 / 无限制三种群管理模式。
- 话题、用户称号、金句开关。
- 最大话题数、最大称号数、最大金句数。
- LLM 重试与退避配置。
- 专用模型配置：
  - 主模型
  - 话题模型
  - 用户称号模型
  - 金句模型
- Prompt 模板配置。
- PDF 输出目录、文件名格式、浏览器路径。
- Base64 图片发送开关。
- 群文件上传开关与目标文件夹。
- 群相册上传开关、相册名、严格模式。
- 增量分析全部配置项。
- 并发相关配置项。
- 调试模式开关。
- 历史摘要存档。
- 增量批次存档。

#### 移除

- AstrBot WebUI 配置页。
- AstrBot `save_config()` / `reload_config()` 语义。
- AstrBot KV 存储。
- AstrBot 默认数据目录工具函数。

#### 形态改变但保留结果

- 原版通过 AstrBot 配置对象读写。
- 迁移后通过本地 `config.toml` 只读加载；必要时后续再补热重载。
- 原版通过 KV 保存摘要、批次、去重状态。
- 迁移后通过 SQLite 持久化。

### 2.7 开发辅助

#### 保留

- 模板本地调试脚本。
- PDF 本地生成脚本。
- 文档体系。

#### 移除

- 依赖 AstrBot mock 的测试脚本写法。

#### 形态改变但保留结果

- 原版脚本通过 mock AstrBot 环境运行。
- 迁移后应改为直接依赖本地配置与本地渲染器。

## 3. 目标架构

## 3.1 总体结构

```text
run.py
src/
├── runtime/
│   ├── app.py                # 程序启动与资源生命周期
│   ├── router.py             # QQ 消息路由与命令解析
│   ├── event_context.py      # 统一的运行时事件上下文
│   └── scheduler.py          # AsyncIOScheduler 封装
├── application/
├── domain/
├── infrastructure/
│   ├── analysis/
│   ├── config/
│   ├── persistence/
│   ├── platform/
│   ├── reporting/
│   └── scheduler/
└── shared/
```

## 3.2 运行时流程

1. 读取 `config.toml`。
2. 初始化日志、存储、OpenAI 客户端、报告渲染器、调度器。
3. 建立 `NapCatClient` 连接。
4. 进入 `async for event in client` / `client.events()` 事件循环。
5. 识别群消息命令并触发应用服务。
6. 自动分析任务由 `AsyncIOScheduler` 触发。

## 3.3 模块职责

### 仍可直接复用

- `src/domain/*`
- `src/application/services/analysis_application_service.py`
- `src/infrastructure/visualization/*`
- `src/shared/trace_context.py`

### 主体逻辑可复用，但需要 NapCat / 独立程序适配

- `src/infrastructure/platform/adapters/onebot_adapter.py`
  - 当前主体逻辑对 QQ / OneBot 是有价值的。
  - 但需要把 AstrBot 时代的 bot 实例约定，收敛到 `napcat-sdk` 的 `NapCatClient`。
  - 同时建议逐步从裸 `call_action(...)` 迁移到 SDK typed methods，并统一 `group_id` / `user_id` 的字符串化约定。
- `src/infrastructure/reporting/*`
  - 报告模板和大部分拼装逻辑可复用。
  - 但需要去掉 AstrBot 路径假设，并接入本地 Playwright 渲染器。
- `src/infrastructure/scheduler/retry.py`
  - 重试队列、退避和“真相检查”主体逻辑可复用。
  - 但需要从 AstrBot `html_render` 契约切换到统一的本地渲染器接口或兼容包装器。

### 需要重写或重构

- `src/infrastructure/config/config_manager.py`
- `src/infrastructure/persistence/history_manager.py`
- `src/infrastructure/persistence/incremental_store.py`
- `src/infrastructure/analysis/llm_analyzer.py`
- `src/infrastructure/analysis/analyzers/base_analyzer.py`
- `src/infrastructure/analysis/utils/llm_utils.py`
- `src/infrastructure/scheduler/auto_scheduler.py`
- `src/infrastructure/platform/bot_manager.py`
- `src/utils/logger.py`
- `scripts/debug_render.py`
- `scripts/mock_pdf_gen.py`

### 可删除或冻结

- `main.py`
- `metadata.yaml`
- `src/application/services/message_processing_service.py`
- `src/application/commands/template_command_service.py`
- `src/infrastructure/platform/adapters/telegram_adapter.py`
- `src/infrastructure/platform/adapters/discord_adapter.py`
- `src/infrastructure/platform/template_preview/*`
- `src/infrastructure/persistence/telegram_group_registry.py`

## 4. 配置方案

## 4.1 建议的配置文件

文件名建议：`config.toml`

```toml
[napcat]
ws_url = "ws://127.0.0.1:3001"
token = ""

[bot]
command_prefix = "/"
bot_self_ids = ["123456789"]
require_admin_for_manual_analysis = true
admin_roles = ["owner", "admin"]

[analysis]
days = 1
max_messages = 1000
min_messages_threshold = 50
group_list_mode = "whitelist"
group_list = ["123456789"]
output_format = "image"
report_template = "scrapbook"

[analysis.features]
topic_analysis_enabled = true
user_title_analysis_enabled = true
golden_quote_analysis_enabled = true

[analysis.limits]
max_topics = 5
max_user_titles = 8
max_golden_quotes = 5

[schedule]
timezone = "Asia/Shanghai"
enable_auto_analysis = false
auto_analysis_time = ["09:00"]

[incremental]
enabled = false
report_immediately = false
interval_minutes = 120
max_daily_analyses = 8
max_messages = 500
min_messages = 20
topics_per_batch = 3
quotes_per_batch = 3
active_start_hour = 8
active_end_hour = 23
stagger_seconds = 10

[llm]
api_key = ""
base_url = ""
api = "responses"
model = "gpt-4o"
topic_model = ""
user_title_model = ""
golden_quote_model = ""
timeout_seconds = 30
max_retries = 0
backoff_seconds = 2
topic_max_output_tokens = 12288
user_title_max_output_tokens = 4096
golden_quote_max_output_tokens = 4096

[report]
enable_user_card = true
enable_base64_image = false
pdf_output_dir = "data/reports"
pdf_filename_format = "群聊分析报告_{group_id}_{date}.pdf"
browser_path = ""

[report.upload]
enable_group_file_upload = false
group_file_folder = "群聊日报"
enable_group_album_upload = false
group_album_name = "群聊日报"
group_album_strict_mode = false

[storage]
sqlite_path = "data/runtime.db"

[performance]
max_concurrent_tasks = 3
max_concurrent_llm = 3
max_concurrent_t2i = 2

[debug]
debug_mode = false
```

说明：

- `[prompts]` 在样例中可以省略，但实现层必须内置默认 Prompt 模板。
- 如果用户显式提供 `[prompts]`，则用户配置优先于内置默认值。
- SQLite 使用标准库 `sqlite3` 即可，首版不要求引入额外 ORM。

## 4.2 配置设计原则

- 首版只做“文件读取”，不做运行时写回。
- 配置文件分组可以按独立程序重新组织，但 `ConfigManager` 首版应同时兼容“旧字段名”和“新字段名”。
- 应在加载阶段把配置归一化为统一的内部视图，尽量不让应用层感知字段迁移。
- Phase 1 保留 `ConfigManager` 现有 public getter 方法名，优先替换其底层数据源为 `config.toml` 归一化视图；聊天命令相关 setter 可以在命令入口删除后再移除。
- 所有原本可通过命令修改的配置，统一改为编辑文件。
- 首版就应完成 `bot`、`analysis.features`、`analysis.limits`、`storage` 等关键分组的归一化，避免“先接事件、后补配置”导致实现反复返工。
- `schedule.timezone` 应显式配置，避免独立程序部署时因为系统时区差异导致调度漂移。
- 当 `llm.api_key` 为空时，不应强制阻塞整个机器人启动；只有在启用语义分析功能或实际触发相关任务时才报配置错误，或者自动降级到 `NoopAnalysisProvider`。
- 后续如需热重载，可增加 `SIGHUP` 或管理命令。

## 4.3 配置兼容建议

为了降低迁移成本，建议首版支持以下别名映射：

- `basic.analysis_days` -> `analysis.days`
- `basic.max_messages` -> `analysis.max_messages`
- `basic.min_messages_threshold` -> `analysis.min_messages_threshold`
- `basic.group_list_mode` -> `analysis.group_list_mode`
- `basic.group_list` -> `analysis.group_list`
- `basic.output_format` -> `analysis.output_format`
- `basic.report_template` -> `analysis.report_template`
- `basic.bot_self_ids` -> `bot.bot_self_ids`
- `basic.bot_qq_ids` -> `bot.bot_self_ids`
- `basic.debug_mode` -> `debug.debug_mode`
- `basic.enable_base64_image` -> `report.enable_base64_image`
- `basic.enable_user_card` -> `report.enable_user_card`
- `auto_analysis.enable_auto_analysis` -> `schedule.enable_auto_analysis`
- `auto_analysis.auto_analysis_time` -> `schedule.auto_analysis_time`
- `analysis_features.*` -> `analysis.features.*`
- `analysis_features.max_topics` -> `analysis.limits.max_topics`
- `analysis_features.max_user_titles` -> `analysis.limits.max_user_titles`
- `analysis_features.max_golden_quotes` -> `analysis.limits.max_golden_quotes`
- `qq_group_upload.enable_group_file_upload` -> `report.upload.enable_group_file_upload`
- `qq_group_upload.group_file_folder` -> `report.upload.group_file_folder`
- `qq_group_upload.enable_group_album_upload` -> `report.upload.enable_group_album_upload`
- `qq_group_upload.group_album_name` -> `report.upload.group_album_name`
- `qq_group_upload.group_album_strict_mode` -> `report.upload.group_album_strict_mode`
- `llm.llm_model` -> `llm.model`
- `llm.llm_retries` -> `llm.max_retries`
- `llm.llm_backoff` -> `llm.backoff_seconds`
- `llm.topic_max_tokens` -> `llm.topic_max_output_tokens`
- `llm.user_title_max_tokens` -> `llm.user_title_max_output_tokens`
- `llm.golden_quote_max_tokens` -> `llm.golden_quote_max_output_tokens`
- `incremental.incremental_enabled` -> `incremental.enabled`
- `incremental.incremental_report_immediately` -> `incremental.report_immediately`
- `incremental.incremental_interval_minutes` -> `incremental.interval_minutes`
- `incremental.incremental_max_daily_analyses` -> `incremental.max_daily_analyses`
- `incremental.incremental_max_messages` -> `incremental.max_messages`
- `incremental.incremental_min_messages` -> `incremental.min_messages`
- `incremental.incremental_topics_per_batch` -> `incremental.topics_per_batch`
- `incremental.incremental_quotes_per_batch` -> `incremental.quotes_per_batch`
- `incremental.incremental_active_start_hour` -> `incremental.active_start_hour`
- `incremental.incremental_active_end_hour` -> `incremental.active_end_hour`
- `incremental.incremental_stagger_seconds` -> `incremental.stagger_seconds`
- `performance.max_concurrent_groups` -> `performance.max_concurrent_tasks`
- `pdf.*` -> `report.*`
- `prompts.topic_analysis_prompts` -> `prompts.topic_analysis_prompts`
- `prompts.user_title_analysis_prompts` -> `prompts.user_title_analysis_prompts`
- `prompts.golden_quote_analysis_prompts` -> `prompts.golden_quote_analysis_prompts`

这样做的好处是：

- 现有 getter 方法可以逐步迁移，而不是一次性推倒。
- 老配置能继续工作，新配置结构也更符合独立程序的直觉。
- 文档、样例和实现可以分阶段收敛，不必一次完成所有重命名。
- 尤其要优先补齐 `report.upload.*`、`incremental.*` 去前缀、`performance.max_concurrent_tasks`、`report.enable_user_card` 这几组映射；它们和当前 getter 的命名差异最大，如果遗漏，最容易出现“样例配置看起来正确，但运行时始终读不到值”的隐性故障。

## 4.4 明确不自动兼容的旧配置

以下旧配置不建议做“字段别名兼容”，而应要求用户显式迁移：

- `llm.llm_provider_id`
- `llm.topic_provider_id`
- `llm.user_title_provider_id`
- `llm.golden_quote_provider_id`

原因：

- 这些字段在 AstrBot 中表示“Provider 选择”，而不是独立程序所需的 `api_key` / `model` / `base_url`。
- 即使保留旧字段名，也无法无损推导出官方 `openai` SDK 所需连接参数。
- 因此应在启动时给出明确错误信息，引导用户改写为新的 `[llm]` 配置。

## 4.5 Prompt 配置策略

- 首版实现必须内置一套默认 Prompt 模板，保证在未提供 `[prompts]` 时，话题、用户称号、金句分析仍能工作。
- 用户提供的 `[prompts]` 只做覆盖，不应成为 analyzer 正常工作的前置条件。
- 当前 analyzer 缺少 Prompt 时会直接返回空字符串，因此迁移时必须优先修正这一点，避免出现“OpenAI 已接通但分析结果始终为空”的隐性故障。
- 建议继续沿用现有三组配置名：
  - `prompts.topic_analysis_prompts`
  - `prompts.user_title_analysis_prompts`
  - `prompts.golden_quote_analysis_prompts`
- 如需兼容旧配置，可先按“整组透传 + 缺省回退内置默认”的方式实现，不必在首版就重写 Prompt 模板体系。

## 5. 存储方案

## 5.1 为什么改用 SQLite

原版依赖 AstrBot KV，独立程序中不再可用。SQLite 更适合：

- 本地部署简单。
- 结构化查询方便。
- 适合历史摘要和增量批次索引。
- 后续可扩展状态查询与管理工具。

## 5.2 建议表结构

### `analysis_history`

- `id`
- `group_id`
- `date_str`
- `time_str`
- `summary_json`
- `created_at`

### `incremental_batches`

- `batch_id`
- `group_id`
- `timestamp`
- `batch_json`
- 索引建议：`(group_id, timestamp)`
- `batch_json` 内部结构应直接复用 `IncrementalBatch.to_dict()`，包含 `last_message_timestamp`、`participant_ids` 等字段，避免调用方重写序列化逻辑。

### `incremental_last_ts`

- `group_id`
- `last_message_timestamp`
- 主键建议：`group_id`

### `runtime_state`

- `key`
- `value_json`

### 额外约束

- `analysis_history` 建议添加唯一约束：`(group_id, date_str, time_str)`。
- SQLite 首版的目标不是做复杂 ORM，而是稳定替代 KV；优先保证接口语义兼容，再考虑表拆分。

## 5.3 存储迁移原则

- `HistoryManager` 保持接口语义不变。
- `IncrementalStore` 保持方法名和调用方逻辑尽量不变。
- 先完成 SQLite 版本，再考虑兼容 JSON 文件导入。

## 6. LLM 方案

## 6.1 替换目标

原版依赖 AstrBot：

- `context.get_provider_by_id`
- `context.get_current_chat_provider_id`
- `context.get_all_providers`
- `context.llm_generate`

迁移后改为本地显式 OpenAI SDK 客户端。

## 6.2 推荐实现（v2.1）

- 在依赖中增加官方 `openai` Python 包。
- 使用 `AsyncOpenAI` 作为全局共享客户端。
- 新项目默认走 `Responses API`；仅在极少数兼容性需求下再局部回退到 `chat.completions.create(...)`。
- 支持为不同分析任务指定不同模型。
- 为避免 SDK 内建重试和应用层重试叠加，客户端初始化时显式设置 `max_retries=0`，统一由应用层控制退避与熔断。
- 显式设置 `timeout`，并通过信号量限制并发。
- 如需继续使用 `aiohttp` 作为 async HTTP 后端，可接入官方 `DefaultAioHttpClient`。

## 6.3 建议的调用封装

- 新建 `OpenAIClient` / `OpenAIAnalysisClient` 封装，统一管理 `AsyncOpenAI` 生命周期。
- 统一把 `responses.create(...)` 的返回结果归一为：
  - 文本输出
  - token usage
  - 原始响应对象
- 首版继续兼容“模型输出 JSON 文本”的现有 analyzers，保留现有 `fix_json`、结果提取和容错解析流程，避免一开始就大改 Prompt。
- 调试模式下保存：
  - prompt
  - 原始响应
  - 最终解析结果
- 后续如需进一步提升稳定性，再考虑将话题 / 用户称号 / 金句逐步升级为 schema-based structured outputs。

## 6.4 保留的能力

- 主模型与任务专用模型。
- Prompt 模板。
- 调试模式下保存 Prompt。
- 统一的 JSON 修复和结果解析流程。

## 7. 渲染与发送方案

## 7.1 统一渲染器接口

- 不建议只把 AstrBot 的 `html_render` 替换为某个 Playwright 调用点；应先定义独立程序自己的渲染接口，再由 `ReportGenerator`、`ReportDispatcher`、`RetryManager` 共同依赖。
- 这是因为当前图片生成、图片失败重试、PDF 生成三条链路都在依赖同一类渲染能力，只替换报告生成入口会留下隐藏耦合。
- 推荐抽象形态：

```python
class ReportRenderer(Protocol):
    async def render_image(
        self,
        html: str,
        image_options: dict[str, Any] | None = None,
    ) -> bytes | str | None: ...

    async def render_pdf(
        self,
        html: str,
        output_path: str | None = None,
    ) -> str | None: ...
```

- 为了降低首版改动量，可再提供一层兼容包装器，把新接口适配为旧的 `html_render(html, data, return_url, image_options)` 调用方式，先让现有 `ReportGenerator`、`ReportDispatcher`、`RetryManager` 跑通，再逐步收敛内部实现。

## 7.2 图片渲染

- 新建本地 Playwright 渲染器。
- 提供与原 `html_render` 相近的调用接口，减少 `ReportGenerator` 改动。
- 优先返回图片二进制或本地临时文件路径。

## 7.3 PDF 渲染

- 保留现有 Playwright PDF 生成思路。
- 安装步骤从聊天命令改为部署步骤：
  - `uv sync`
  - `uv run playwright install chromium`

## 7.4 消息发送

- 文本：`send_group_msg`
- 图片：`send_group_msg` + `image` segment
- 文件：`upload_group_file`
- 群相册：`upload_image_to_qun_album` / 兼容回退 API
- 优先使用 `napcat-sdk` typed methods；仅对少数兼容性接口保留 `call_action(...)` 回退。

## 7.5 失败处理

- 保留图片发送失败后的重试队列。
- 保留“超时后检查历史消息确认是否已发出”的逻辑。
- 保留文本回退。
- 对 `group_id` / `user_id` 统一采用“事件输入可为 `int`，SDK 调用时一律字符串化”的约定，避免 typed API 与旧实现混用时出现隐式类型问题。

## 8. 调度方案

## 8.1 传统模式

- 继续支持多个每日时间点。
- 每个时间点为所有启用群生成完整日报。

## 8.2 增量模式

- 按间隔在活跃时段内触发增量分析。
- 在最终报告时间点生成滑动窗口合并报告。
- 保留交错启动、超时控制、批次清理。

## 8.3 实现方式

- 使用 `APScheduler.AsyncIOScheduler`。
- 启动时注册任务。
- 以 `schedule.timezone` 作为显式调度时区。
- 配置变化后通过重启进程生效。

## 9. 详细迁移步骤

## 9.1 Phase 0：准备阶段

- 保留 Python `3.14`。
- 在当前仓库基线上补充官方 `openai` 依赖；`napcat-sdk`、`aiohttp`、`apscheduler`、`jinja2`、`playwright` 已在项目依赖中。
- 完成 `uv sync`，并确认运行环境仍为 Python `3.14.x`。
- 完成 `uv run playwright install chromium`。
- 确认 `napcat-sdk` CLI 可用，便于后续按需查询 typed API 与事件类型。
- 新建 `config.toml.example`。

## 9.2 Phase 1：跑通最小闭环

目标：

- 机器人能启动。
- 能读取并归一化 `config.toml`。
- 能处理 `/群分析`。
- 能执行管理员权限校验。
- 能发文本报告。
- 不依赖 AstrBot LLM 就能形成最小可运行闭环。

步骤：

1. 新建 `config.toml.example`，并先实现“文件加载 + 归一化视图 + 兼容旧 getter”的 `ConfigManager`。
2. 在这一阶段保留 `ConfigManager` 现有 public getter 方法名，只替换底层数据源；聊天命令相关 setter 可以先保留空壳或延后删除。
3. 为 Prompt 增加内置默认值回退逻辑，避免 Phase 2 接入 OpenAI 时出现“配置缺失即空 Prompt”的隐藏故障。
4. 在进入 NapCat 事件链路前，先完成一个“宿主剥离子阶段”，把当前不能脱离 AstrBot 独立存在的横切依赖替换为本地实现、占位实现或显式禁用：
   - `src/utils/logger.py` 改为标准库 `logging` 封装，不能再直接依赖 AstrBot logger。
   - `ConfigManager.save_config()` 及相关 setter 首版可以保留为 no-op 或显式报“不支持运行时写回”，但不能再要求 AstrBot 配置对象存在。
   - `HistoryManager` 至少要提供一个非 AstrBot 的可运行实现（SQLite、JSON 文件或临时 no-op 均可），避免主链路在 `save_analysis()` 处失败。
   - `AutoScheduler`、`RetryManager`、`ReportDispatcher` 当前依赖的 `context.cron_manager.scheduler` 与 `html_render`，在 Phase 1 可以暂不接入，但应用启动路径必须允许它们缺席。
5. 新建 `run.py`。
6. 新建 `src/runtime/app.py`。
7. 新建 `src/runtime/router.py`。
8. 新建 `src/runtime/event_context.py`。
9. 用 `NapCatClient` 建立 QQ 连接。
10. 在 `router` 中只接入 `GroupMessageEvent`，解析 `/群分析 [天数]`，并基于 `sender.role` 做管理员权限判断。
11. 重写 Bot 管理器为单 QQ Bot 模式，并让适配器直接持有 `NapCatClient`。
12. 对 `onebot_adapter` 先完成一轮 ID 字符串化和 typed API 适配：
   - `send_group_msg`
   - `get_group_msg_history`
   - `upload_group_file`
   - `upload_image_to_qun_album`
13. 保留 `AnalysisApplicationService`，先跑“纯统计 + 文本输出”。
14. 在此阶段使用 `NoopAnalysisProvider` 或临时关闭 `analysis.features.*`，避免 LLM 迁移未完成时卡住主链路。

说明：

- 这一阶段的核心目标是“把 AstrBot 宿主剥离掉”，不是“顺手重写整个配置接口层”。
- 如果 Phase 1 就同步替换 getter 名称、配置结构、命令入口和调度器入口，返工概率会明显上升。
- 如果保留 `AnalysisApplicationService` 主体逻辑不动，就必须同步给它一个非 AstrBot 的 `HistoryManager`；否则即使 QQ 连接、命令解析和文本报告都打通，流程也会在持久化摘要这一步中断。
- 如果 Phase 1 暂不恢复图片链路和定时调度，运行入口就不要强制初始化 `RetryManager`、`ReportDispatcher`、`AutoScheduler`，或至少要为它们提供可安全跳过的占位实现。

## 9.3 Phase 2：接入 OpenAI SDK

目标：

- 恢复话题、用户称号、金句分析能力。
- 用官方 `openai` Python 库替换 AstrBot Provider。

步骤：

1. 在依赖中加入 `openai`。
2. 新建 `src/infrastructure/analysis/openai_client.py`。
3. 用 `AsyncOpenAI` + `Responses API` 封装统一调用入口。
4. 重写 `llm_analyzer.py`、`base_analyzer.py`、`llm_utils.py`，把旧的 Provider 选择逻辑改为模型选择逻辑。
5. 显式处理：
   - `timeout`
   - `max_retries`
   - token usage
   - JSON 修复
   - 调试模式落盘
6. 验证在 `analysis.features.*` 打开时，手动 `/群分析` 可以稳定产出完整文本报告。

## 9.4 Phase 3：恢复图片与 PDF

目标：

- 保留图片与 PDF 输出能力。

步骤：

1. 新建本地 Playwright 渲染器，并先提供统一的 `ReportRenderer` 接口。
2. 提供一层兼容包装器，先满足旧 `html_render` 调用形态。
3. 适配 `ReportGenerator` 的渲染调用。
4. 适配 `ReportDispatcher` 与 `RetryManager` 的渲染调用。
5. 恢复图片重试。
6. 恢复 PDF 生成。

## 9.5 Phase 4：恢复自动分析

目标：

- 恢复定时日报。

步骤：

1. 用 `AsyncIOScheduler` 改写 `AutoScheduler`。
2. 用配置文件替换原命令式开关控制。
3. 保留群过滤、并发限制、超时控制。
4. 明确使用 `schedule.timezone` 注册 cron / interval 任务。

## 9.6 Phase 5：恢复增量分析

目标：

- 恢复增量批次、滑动窗口和最终报告。

步骤：

1. 用 SQLite 改写 `IncrementalStore`。
2. 恢复批次保存和最后时间戳去重。
3. 恢复最终报告合并。
4. 恢复增量立即报告调试模式。

## 9.7 Phase 6：清理多平台与 AstrBot 残留

目标：

- 让代码库只保留 QQ-only 逻辑。

步骤：

1. 移除 Telegram / Discord 适配器。
2. 移除 `main.py` 插件入口。
3. 移除模板预览 Telegram 路由。
4. 移除 AstrBot logger、路径工具、上下文对象等残留依赖。
5. 更新 README 和部署文档。

## 10. 文件级改造清单

## 10.1 新建文件

- `run.py`
- `config.toml.example`
- `src/runtime/app.py`
- `src/runtime/router.py`
- `src/runtime/event_context.py`
- `src/runtime/scheduler.py`
- `src/infrastructure/persistence/sqlite_store.py`
- `src/infrastructure/analysis/openai_client.py`
- `src/infrastructure/analysis/noop_analysis_provider.py`
- `src/infrastructure/reporting/playwright_renderer.py`

## 10.2 重写文件

- `pyproject.toml`
- `uv.lock`
- `src/infrastructure/config/config_manager.py`
- `src/infrastructure/persistence/history_manager.py`
- `src/infrastructure/persistence/incremental_store.py`
- `src/infrastructure/analysis/llm_analyzer.py`
- `src/infrastructure/analysis/analyzers/base_analyzer.py`
- `src/infrastructure/analysis/utils/llm_utils.py`
- `src/infrastructure/scheduler/auto_scheduler.py`
- `src/infrastructure/platform/bot_manager.py`
- `src/utils/logger.py`
- `scripts/debug_render.py`
- `scripts/mock_pdf_gen.py`

## 10.3 尽量少改的文件

- `src/application/services/analysis_application_service.py`
- `src/domain/*`
- `src/infrastructure/platform/adapters/onebot_adapter.py`
  - 尽量保留消息转换、历史拉取、发送回退等现有逻辑。
  - 但 Phase 1 就要先完成：
    - bot 实例接入方式适配到 `NapCatClient`
    - `group_id` / `user_id` 的统一字符串化
    - 核心 API 优先切换到 `napcat-sdk` typed methods
    - 仅为兼容性较差的边缘接口保留 `call_action(...)` 回退
- `src/infrastructure/reporting/*`
  - 模板可复用，但要把头像缓存目录、调试输出目录等路径假设改为独立程序本地目录。
- `src/infrastructure/visualization/*`
- `src/infrastructure/scheduler/retry.py`
- `src/shared/trace_context.py`

## 10.4 删除或冻结的文件

- `main.py`
- `metadata.yaml`
- `src/application/services/message_processing_service.py`
- `src/application/commands/template_command_service.py`
- `src/infrastructure/persistence/telegram_group_registry.py`
- `src/infrastructure/platform/adapters/telegram_adapter.py`
- `src/infrastructure/platform/adapters/discord_adapter.py`
- `src/infrastructure/platform/template_preview/router.py`
- `src/infrastructure/platform/template_preview/telegram_preview_handler.py`

## 11. 风险与应对

## 11.1 风险：AstrBot 依赖面比预期更深

表现：

- 某些组件虽然不直接 import AstrBot，但默认依赖其上下文语义。
- 典型例子包括：
  - logger 直接绑定 AstrBot logger
  - 调试数据路径直接依赖 AstrBot path helper
  - 某些命令服务和消息处理服务直接依赖 AstrBot 事件对象

应对：

- 先以“最小闭环”验证运行链路。
- 优先替换“横切关注点”：
  - 日志
  - 路径
  - 配置加载
  - LLM Provider 入口
- 只在确认必要时再调整应用层接口。

## 11.2 风险：Playwright 渲染行为与原宿主不同

表现：

- 图片尺寸、字体、分页、截图质量与原版有差异。

应对：

- 封装统一渲染器。
- 保留多套渲染策略与回退。

## 11.3 风险：OpenAI Responses API 输出结构与旧 Provider 语义不同

表现：

- 原先 AstrBot 统一过一层，迁移后需要自行处理 `Responses API` 的返回结构、usage 提取和文本归一化。

应对：

- 在 `openai_client.py` 中统一做响应归一化，不把 SDK 原始结构泄漏到 analyzer 层。
- 保留 JSON 修复、提取和重试逻辑。
- 在调试模式下保存 Prompt 与原始响应。

## 11.4 风险：增量模式持久化正确性

表现：

- SQLite 版索引和批次清理逻辑容易与 KV 版细节不一致。

应对：

- 先迁移接口，再逐步验证：
  - 保存批次
  - 查询窗口
  - 去重时间戳
  - 过期清理

## 11.5 风险：NapCat SDK typed API 与旧 OneBot 调用约定不一致

表现：

- 旧实现大量依赖 `call_action(...)`，并混用了 `int(group_id)` 与 `str(group_id)`。
- `napcat-sdk` 的 typed methods 在 `send_group_msg`、`get_group_msg_history`、`upload_group_file` 等接口上更偏向字符串 ID。
- 如果迁移初期不先统一 ID 约定，很容易出现“部分接口正常、部分接口 silent failure”的排查黑洞。

应对：

- 在 Phase 1 明确制定“SDK 出口一律字符串化”的约定。
- 优先替换高频核心 API 到 typed methods，减少动态 action 名和参数拼写错误。
- 将 `call_action(...)` 限制在 typed methods 尚未覆盖或兼容性不稳定的少数接口。

## 11.6 风险：OpenAI SDK 默认重试与应用层重试叠加

表现：

- 官方 `openai` SDK 自带默认重试语义，如果直接套在现有 retry / circuit breaker 外层，容易出现重试次数膨胀、超时变长、日志难以判断真实失败点。

应对：

- 初始化客户端时显式设置 `max_retries=0`。
- 统一由应用层控制退避和熔断。
- 在日志中记录任务类型、模型名、耗时和 token usage，便于排查。

## 11.7 风险：Prompt 配置缺失导致分析静默退化

表现：

- 现有 analyzer 在拿不到 Prompt 模板时会返回空字符串。
- 如果迁移时仅仅把 Prompt 从 AstrBot 配置搬到 `config.toml`，但没有提供内置默认值，可能出现“OpenAI 客户端正常、分析流程正常、最终结果为空”的隐蔽故障。

应对：

- 实现层必须提供内置默认 Prompt。
- 用户配置只做覆盖，不应成为 analyzer 可运行的先决条件。
- 在调试模式下记录最终使用的是“内置 Prompt”还是“用户覆盖 Prompt”，便于排查。

## 12. 验收清单

- 能连接 NapCat。
- 能正确识别 QQ 群消息。
- `/群分析` 默认仅群主 / 管理员可触发。
- `/群分析` 能生成文本报告。
- 图片报告能成功发送。
- PDF 报告能成功生成并发送。
- 使用官方 `openai` Python 库的 LLM 请求可成功返回结果。
- `Responses API` 的 usage 与文本结果能被正确归一化。
- 在未提供 `[prompts]` 时，语义分析仍可依赖内置默认 Prompt 正常工作。
- 自动分析能按多个时间点触发。
- 增量分析能保存批次并生成最终报告。
- 群白名单 / 黑名单能通过配置文件生效。
- 群文件上传与群相册上传可用。
- LLM 专用模型配置可用。
- 调试模式可保存 Prompt / 中间数据。
- 历史分析和增量批次可在本地存储中查询到。

## 13. 推荐实施顺序

推荐严格按以下顺序推进：

1. 接入本地配置文件并完成归一化。
2. 跑通 QQ 连接与 `/群分析` 文本版。
3. 统一 `onebot_adapter` 的 ID 约定并切换核心 typed API。
4. 为 Prompt 提供内置默认值回退，确保 OpenAI 接入前后的配置行为一致。
5. 接入官方 `openai` Python 库并恢复语义分析。
6. 先定义统一渲染器接口，再接入本地图片渲染。
7. 恢复自动分析。
8. 恢复增量分析。
9. 恢复群文件 / 群相册上传。
10. 清理多平台与 AstrBot 残留。

这个顺序的好处是：任何阶段都可以停在一个可运行状态，不会长时间处于“半废仓库”。
