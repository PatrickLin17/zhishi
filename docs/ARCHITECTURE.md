# 架构设计

> 本文记录当前稳定架构与业务契约。若本文与代码冲突，以代码为准，并在同次改动中同步更新本文。

## 快速导航

- 排班算法/逻辑模块：稳定门面看 `src/local_scheduler/services/schedule_service.py`，唯一求解入口看 `src/local_scheduler/solver/scheduler.py`；输入契约、值函数、预处理、贪心初始解、执行、约束、目标、员工需求和诊断分别在同目录的 `scheduler_contracts.py`、`scheduler_values.py`、`scheduler_preprocessing.py`、`scheduler_hint.py`、`scheduler_execution.py`、`scheduler_constraints.py`、`scheduler_objectives.py`、`scheduler_requests.py`、`scheduler_diagnostics.py`，OR-Tools 的延迟加载边界在 `solver/ortools_runtime.py`，规则定义看 `src/local_scheduler/rules.py`。发布、调整、版本、公平/欠休、需求工作流、编辑、候选推荐、冲突分析、排班前检查和统一排后校验分别在服务目录的 `schedule_publication_service.py`、`schedule_adjustment_service.py`、`schedule_version_service.py`、`schedule_fairness_service.py`、`schedule_request_service.py`、`schedule_edit_service.py`、`schedule_candidate_recommendation_service.py`、`schedule_conflict_analysis_service.py`、`schedule_preflight_service.py`、`schedule_validation_service.py`。
- 后台任务与候选比较：先看 `src/local_scheduler/services/schedule_job_service.py`、`src/local_scheduler/services/schedule_candidate_batch_service.py`、`src/local_scheduler/auto_schedule_runner.py`、`src/local_scheduler/candidate_batch_runner.py`。
- 数据读写：稳定门面看 `src/local_scheduler/repositories/schedule_repository.py`；主数据、周期/需求/预测/生产力输入、发布、调整、后台任务、候选、版本、公平/欠休和员工需求 SQL 分别在同目录的 `schedule_master_data_repository.py`、`schedule_input_repository.py`、`schedule_publication_repository.py`、`schedule_adjustment_repository.py`、`schedule_job_repository.py`、`schedule_candidate_repository.py`、`schedule_version_repository.py`、`schedule_fairness_repository.py`、`schedule_request_repository.py`，共享值转换在 `schedule_repository_values.py`，表结构看 `src/local_scheduler/db/schema.sql`。
- API/桌面调用链：唯一应用组装入口看 `src/local_scheduler/api/app.py`；主数据、出勤、后台任务、候选、版本、公平/欠休、需求、正式发布、线下调整和值班表路由按领域放在 `src/local_scheduler/api/routes/`，桌面接缝看 `renderer/api.ts`、`electron/preload.cjs`。
- Renderer 与样式：`renderer/App.tsx` 作为桌面外壳，负责五个工作区导航、顶部页签与周期导航、共享周期/设置上下文、跨页会话和页面生命周期；`renderer/pageRegistry.ts` 同时定义深链用的 `PAGE_KEYS`/`PAGE_NAMES` 与侧栏用的 `WORKSPACES`。`renderer/pages/` 保留各业务页编排，班表和周期页的首轮重数据分别由 `hooks/useSchedulePrimaryData.ts`、`hooks/useCycleDemandData.ts` 持有，活动请求失效与动效后提交复用 `renderer/navigationLifecycle.ts`；导入预检弹窗连同 antd 表格由 `ImportButton` 在导入流程中按需加载，不进入首屏主包；首次导览与页签组件位于 `renderer/components/layout/`。共享交互在 `renderer/components/`，纯值、派生和页面会话在 `renderer/utils/`。`renderer/styles.css` 是稳定样式入口，按原层叠顺序引入 `renderer/styles/` 的十三个职责文件；选择器、变量、关键帧、动效声明和导入顺序由 `scripts/renderer-style-contract-check.mjs` 保护，导航生命周期由 `scripts/navigation-performance-contract-check.mjs` 保护，工作区/教程/任务查找由 `scripts/workspace-interaction-check.mjs` 保护。
- Excel 导入导出：稳定门面看 `src/local_scheduler/services/import_service.py` 与 `src/local_scheduler/exports/excel_exporter.py`；导入的共享值、预检、主数据、个人需求和班表调整分别在 `import_service_values.py`、`import_service_preflight.py`、`import_service_master_data.py`、`import_service_requests.py`、`import_service_schedule_adjustments.py`，导出报表、模板、数据帧、样式和值函数分别在 `src/local_scheduler/exports/excel_export_reports.py`、`excel_export_templates.py`、`excel_export_frames.py`、`excel_export_styles.py`、`excel_export_values.py`。
- 自有代码健康：运行 `scripts/code_health_report.py`；例外及逐项理由在 `scripts/code_health_exceptions.json`。默认全量覆盖 Git tracked 与未忽略的 untracked Python、TypeScript/JavaScript 和 CSS；后续任务可重复传入 `--changed-path <path>`，只输出改动路径及其直接依赖/调用方。
- 验收脚本：算法优先跑 `scripts/rule_constraints_check.py`、`scripts/scheduling_mvp_check.py`、`scripts/forecast_capacity_check.py`；版本/导出优先跑 `scripts/version_management_check.py`。

## 目标

本工具面向纯本地 Windows 客服排班场景。运行时不访问大模型、外部 API 或云服务，业务数据保存在本地 SQLite。桌面交互层统一使用 Electron + React，Python 负责本地 API、数据处理、导入导出和排班求解。

## 运行链路

1. `electron/main.cjs` 启动桌面壳；`electron/runtime.cjs` 统一检查运行文件及可写目录、解析源码/成品启动命令，以带单次请求超时的本机 HTTP 就绪检查等待后台。源码拉起 `.venv` 的 `python -m local_scheduler.api.server`；成品拉起随包 `backend/local-scheduler-api.exe`，不依赖本机 Python/Node，也不沿用外部 `PYTHONHOME/PYTHONPATH`。后台提前退出、无法执行、就绪超时分别说明原因并保留 stderr。
2. `electron/preload.cjs` 注入 `window.schedulerApi`，附带本地 API base URL 和启动 token。
3. `renderer/api.ts` 封装前端请求；桌面环境走 preload，调试环境可走 `VITE_SCHEDULER_API_URL`。
4. `src/local_scheduler/api/app.py` 暴露 FastAPI 路由，只监听本机地址，并用 `x-scheduler-token` 做访问保护。
5. API 路由调用 `services/` 编排业务，`repositories/` 负责 SQLite 读写。

运行文件与可写状态分离：`paths.runtime_root()` 只定位源码/冻结程序目录；`paths.state_root()` 优先使用 `LOCAL_SCHEDULER_HOME`，冻结成品默认 `%LOCALAPPDATA%\LocalScheduler`，源码默认仍为仓库根。数据库、临时 worker 文件和默认导出归属状态目录；Electron 成品日志也使用该目录，源码日志仍在仓库。`LOCAL_SCHEDULER_DB` 优先覆盖数据库。成品不读取旧包或源码的默认库，不自动迁移或覆盖数据；测试必须指定隔离目录/数据库。冻结入口 `packaged_entry.py` 只允许现有自动排班、候选批次、人力比较三个 worker，保持服务层与算法不变。

自动排班主流程：

`POST /schedule/{cycle_id}/run` -> `ScheduleService.auto_schedule()` -> `_load_input()` -> `Scheduler.solve()` -> `replace_auto_schedule()` -> `_validate_current_schedule()` -> 写入 `schedule_detail`、`schedule_conflict`、`rest_debt`、`fairness_ledger`、`schedule_scorecard`。

后台自动排班流程：

`POST /schedule/{cycle_id}/jobs` 以 `performance_profile`（`quiet`、`balanced` 默认、`priority`）创建本地作业 -> `ScheduleJobService` 启动单个 `auto_schedule_runner` 子进程 -> runner 读取内存输入后关闭 SQLite 连接并调用 `Scheduler.solve()` -> 作业服务轮询进度与结果 -> 完成时核对 `base_version_id` 未变化 -> `ScheduleService.apply_background_auto_schedule_result()` 复用自动排班的校验、评分卡、欠休、公平账本和版本写入链路。

- `quiet`、`balanced`、`priority` 分别让 Windows 子进程使用空闲、低于常规、常规优先级；三档始终使用同一套规则、目标函数、线程数和提前停止标准，不向求解器传入用户时限。后台任务在 CP-SAT 返回 `optimal` 或 `feasible` 时写入班表；`incomplete`、`infeasible`、`failed` 与取消/中断/过期/基础版本变化都不写入。旧同步 `POST /schedule/{cycle_id}/run` 保持原有时限语义。
- `GET /schedule/{cycle_id}/jobs` 与 `GET /schedule/{cycle_id}/jobs/{job_id}` 返回运行方式、作业阶段、进度、已用时和终态；`POST /schedule/{cycle_id}/jobs/{job_id}/cancel` 终止本机求解进程。
- SQLite 的 `schedule_job.active_slot` 保证全局只有一个 queued/running/cancelling 作业。启动时记录当前 `schedule_version`；若完成前班表版本已变化，作业状态为 `stale`，不会写入结果。
- cancel、failed、interrupted、stale、历史 `expired` 记录与 solver 未完成都只更新作业记录，不覆盖 `schedule_detail`、冲突、评分、账本或版本。新的后台任务没有产品时限或到期终止逻辑；桌面 sidecar 重启会把活动作业标记为 `interrupted`；runner 本身从不写入班表。
- 旧的 `POST /schedule/{cycle_id}/run` 同步接口保留兼容语义。
- `POST /schedule/{cycle_id}/run`、`POST /schedule/{cycle_id}/jobs` 与 `POST /schedule/{cycle_id}/candidate-batches` 都可携带可选的 `staffing_strategy`，服务会在启动时解析实际人力策略；候选批次会将该次使用的人力策略写入快照。`GET /staffing-policy` 返回本地日期规则，`PUT /staffing-policy` 提交 `holidays`；每条记录包含日期、名称、`day_type`（法定节假日/调休工作日）和 `staffing_mode`（尽量少排/按平时/适当多排）。

候选批次流程：

`POST /schedule/{cycle_id}/candidate-batches` 创建一个 `job_kind = candidate_batch` 的本机 worker，与自动排班共用 `schedule_job.active_slot` 互斥锁。若旧班表尚未有版本，启动时只补一份既有状态的 `baseline` 快照，供过期保护使用；它不是候选版本。worker 从同一份输入、启动时冻结的规则/模板与人力策略、以及基础版本出发，按 `coverage -> cost -> fairness -> preference` 单进程顺序求解；runner 只读取 SQLite、写入临时结果文件，服务端逐份写入 `schedule_candidate_*` 专用快照。生成候选不会改动 `schedule_detail`、冲突、评分卡、欠休、公平账本或直接生成四个正式版本；部分完成时已完成项仍可查看，且其中已完成并证明最优的候选仍可应用。`POST /schedule/{cycle_id}/candidate-batches/{batch_id}/cancel` 只停止正在运行的 worker：已完成的最优快照保留可比较/应用，未完成项标记取消，当前班表及其版本保持不变。`GET /schedule/{cycle_id}/candidate-batches`、详情和候选矩阵只返回快照；`POST .../plans/{plan_id}/apply` 只允许 `optimal` 候选，在一个 `BEGIN IMMEDIATE` 写事务中重检基础版本，随后复用自动排班的校验、欠休、公平账本、评分卡和版本写入链路，并且只创建一个 `candidate_plan_apply` 正式版本。

## 分层

- `electron/`、`renderer/`、`assets/`：Electron + React 桌面壳，负责界面、文件选择、导出路径选择和用户交互。
- `src/local_scheduler/api/`：本地 sidecar HTTP API，做请求校验、路径解析、响应序列化和 token 保护。
- `src/local_scheduler/services/`：业务编排层，处理导入、周期、排班、确认、调整、导出等流程。
- `src/local_scheduler/repositories/`：SQLite 数据访问层，集中封装 SQL；业务层不应散落复杂 SQL。
- `src/local_scheduler/importers/`：Excel 字段映射、需求矩阵、请假/排班模板解析，字段映射保存在 `import_mapping`。
- `src/local_scheduler/solver/`：排班求解、绝对约束建模、强/弱目标函数和诊断；不要直接访问数据库或前端。
- `src/local_scheduler/exports/`：Excel 导出、颜色和现有模板样式兼容。

`ScheduleService` 与 `ScheduleRepository` 是现有桌面、后台任务、脚本和测试继续使用的稳定门面。上述服务领域采用 mixin 拆分实现，但仍由同一个 `ScheduleService` 实例复用求解器、评分器、规则、版本、欠休与公平计算，不允许在领域文件复制临时业务判断。仓储领域也采用 mixin：每个方法始终使用 `ScheduleRepository` 构造时传入的同一个 `sqlite3.Connection`，不得自行创建连接、提交或改变调用方事务边界，SQL 顺序仍由原服务编排决定。`create_app()` 仍是唯一 FastAPI 应用入口，`api/routes/` 领域模块只负责按原顺序注册原有路由、请求校验和错误映射，不创建平行应用或业务链路。

`repositories/__init__.py` 与 `importers/__init__.py` 是惰性门面：访问公开名称时才加载对应子模块，包初始化本身不导入 pandas、openpyxl 或 OR-Tools。纯请求选项卡常量位于 `importers/request_options.py`，排班服务和仓储不需要为此加载工作簿解析器；真正处理文件的导入、预检和导出入口才局部加载导入/导出服务。这样 API 启动时间和排班查看不依赖表格处理或求解器动态库，测试中的缺失依赖与导入边界由 `tests/test_import_boundaries.py` 保护。

## 数据库

核心表在 `src/local_scheduler/db/schema.sql`，迁移补丁在 `src/local_scheduler/db/database.py`。

- 主数据：`employee`、`position`、`backup_capability`、`shift`、`position_shift_staffing`、`productivity`。
- `productivity` 的个人记录支持 `cpd_mode = fixed | percent`：固定值直接使用 `cpd`；百分比模式持久化 `cpd_percent`（10%～200%），每次读取和排班计算都按当日有效的岗位默认 CPD 动态换算，岗位默认值变更后不回写个人记录。历史库迁移后的既有记录保持 `fixed`，原仅含 CPD 的 Excel 继续按固定值导入；带“CPD 设置方式/CPD 百分比”的行可导入百分比模式。岗位默认记录本身只允许固定值。
- 周期与输入：`schedule_cycle`、`schedule_request`、`schedule_request_event`、`demand_forecast`（含 `minimum_staff` 与可选 `buffer_staff`）、`forecast_interval`。个人需求在服务端区分直接生效的必须遵守事项与需要排班人取舍的普通希望；当前状态、周期/工作版本、时间和修改前后由数据库自动记录，不保存提交人、处理人或审批人。
- 输出与追踪：`schedule_detail`、`schedule_conflict`、`schedule_change_log`、`schedule_archive`、`rest_debt`、`rest_debt_detail`、`fairness_ledger`、`schedule_scorecard`、`schedule_run_config`、`schedule_run_history`、`schedule_job`（以 `job_kind` 区分自动作业和候选批次）、`schedule_candidate_batch`、`schedule_candidate_plan`、`schedule_candidate_plan_assignment`、`schedule_version`、`schedule_version_assignment`、`schedule_publication`、`schedule_publication_delivery`、`schedule_publication_delivery_event`、`attendance_exception`、`attendance_exception_event`、`duty_roster_plan`、`duty_roster_slot`、`duty_roster_assignment`、`duty_roster_exclusion`、`duty_roster_change_log`。候选三表仅保存可比较的只读方案快照，不是正式版本；值班表五表也不属于正式班表版本。`schedule_publication` 只追加主班表的发布、重新发布和撤回事件，并冻结业务摘要与简报；撤回保留原事件、版本、摘要和交付，不删除历史，也不等同版本回滚。员工交付件按发布、版本和员工冻结身份与个人班次；发送与确认分别以 `pending`、`delivered`、`confirmed` 只追加事件记录，发布不会自动记作已发送或已确认。重新发布按员工实际班次指纹判断：未变化人员通过前序交付件保留原发送/确认事实和时间，变化人员重新进入 `pending` 并标记需要再次确认。旧库只扩展空发布/交付及实际出勤契约，不把既有业务记录推断成正式发布、员工确认或出勤异常；原 `delivered` 仅表示已发送，不推断员工已确认。`schedule_job` 与 `schedule_candidate_batch` 会冻结本期基础版本及上期发布依据组成的服务端写入指纹，旧库缺少该字段的历史记录保持可读。
- 配置与模板：`rule_config`、`import_mapping`、`app_config`、`local_holiday`、`excel_template_profile`。`local_holiday` 保存本机日期、名称、日期类型和节假日人数倾向，不联网同步日历；旧 `multiplier` 列只为数据库兼容保留，新写入固定为 1，旧 `app_config.uniform_hourly_cost` 在保存新策略时删除且不再参与排班或展示。

涉及表结构、规则默认值或导入字段的改动，应同步 schema、迁移、repository、service、API 和相关验收脚本。

## 排班算法契约

`Scheduler.solve(data, progress_callback=None)` 是当前求解器入口，输入为 `ScheduleInput`，输出为 `SolveResult`。求解器应只处理内存数据，不读写 SQLite，不调用 API，不依赖前端状态。

当前实现使用 OR-Tools CP-SAT。若 OR-Tools 不可用，会返回 `status = "missing_ortools"`、`termination_reason = "missing_ortools"` 的失败结果，不能显示为“已证明无解”；当前没有本地贪心/备用求解器。

API 进程、页面组装和普通班表读取都不导入 OR-Tools、pandas 或 openpyxl；只有真正进入 `Scheduler.solve()` 时才通过 `solver/ortools_runtime.py` 加载 CP-SAT，只有导入预检、Excel 导入导出等需要工作簿的端点才加载表格处理栈。这让服务启动不被求解器动态库和表格解析器拖慢，也让缺失 OR-Tools 时仍能打开应用并返回既有失败终态。`scheduler.py` 与 `scheduler_execution.py` 保留可选 `cp_model` 属性的兼容读取，供现有测试与诊断使用。

人力策略在启动自动排班时一次性选择：`cost_control` 只使用 `minimum_staff`，`balanced` 增加 `ceil(buffer_staff / 2)`，`service_guarantee` 增加全部 `buffer_staff`。`minimum_staff` 始终保留为基础覆盖底线；缓冲不会绕过锁定、请假、技能、每人每天一班或既有最高人数。策略目标之外的人力会被低权重覆盖项抑制，但流入量承接、最低人数、休息和岗位资格等现有保护仍优先。

日期规则先于普通人力策略确定当天目标：法定节假日的 `minimum` 强制只取最低人数，`normal` 沿用本次人力策略，`buffer` 强制采用全部缓冲；调休工作日无论登记值如何都按普通工作日和本次人力策略处理。请假、岗位资格、每人每天一班、最低/最高人数等保护仍高于日期人数倾向；高级规则只在合格候选之间优化休息、公平、个人需求和班次体验，不与日期规则形成同层权重竞争。H04 计算每周休息时先排除法定节假日，再要求其余可计算工作日满足原周休目标，因此节假日未排班记为独立的节假日 OFF，不能替代每周休息；调休工作日仍进入 H04 普通工作日口径。

岗位范围与跨岗支援由服务端统一决定。`POST /schedule/{cycle_id}/run`、`/jobs`、`/candidate-batches` 和排班前健康检查都接受 `position_scope`；服务端去重并只接受已启用岗位。单岗位范围只使用该岗位的生效主岗人员，并关闭跨岗支援；两个及以上岗位才允许已选岗位之间、且人员已维护的有效跨岗支援。范围外既有安排、人工调整和锁定项会作为固定占用参与当天与休息间隔校验；应用结果只替换范围内的自动安排，随后用合并后的完整班表刷新冲突、评分、欠休、公平账本和正式版本。

同步排班、后台作业、候选批次、运行配置、运行历史和正式版本都会冻结 `position_scope` 与实际跨岗模式，并继续执行基础版本保护。接口向前端返回业务可读的“单岗位排班，仅安排本岗人员”或“多岗位联合排班，可在已选岗位间跨岗支援”说明；前端不自行判断候选资格、覆盖或公平。

岗位页的 `position_shift_staffing` 是长期最低/最高人数的唯一维护来源；周期页不再新增、编辑或导入岗位/班次人数，`PUT /demand/{cycle_id}` 与 `demand` / `demand_matrix` 导入均返回 410。升级前的周期人数记录不静默删除：草稿周期可先取得带工作版本和行指纹的停用预览，再原子停用；历史或已发布周期保持原样，停用记录继续可追溯但不再进入求解。周期页只导入流入量预测，且只有岗位启用预测产能时才进入人力计算；没有预测时仍按岗位页人数上下限排班，不警告也不阻止排班。预测应配人数由服务端按 CPD 与岗位上下限计算，renderer 不自行换算。

候选批次的四种 profile 是同一输入的临时内存目标权重变体，不会切换 `cost_control` 等人力策略，也不会改变普通 `ScheduleInput` 的默认语义：覆盖方案提高 H01/H06 的缺口权重；内部兼容 ID 仍为 `cost` 的“精简用工”方案在覆盖、休息等更高优先级之后按班次带薪工时减少总排班工时，不计算货币金额；公平和偏好方案分别提高既有公平、偏好软目标权重。

当前求解使用一个统一的 CP-SAT 目标模型，主岗位和有效 Backup 候选会在同一轮中共同权衡；不会先写入主岗位草案再二次替换。

关键建模：

- 日期来自 `Cycle.start_date` 到 `Cycle.end_date` 的闭区间。
- 候选员工只使用 `status == "active"` 的员工；入职日当天起可排，离职日当天起不可排。
- 候选班次只使用 `is_work_shift` 的班次。
- 岗位槽位来自周期需求、岗位 × 班次默认人力配置、锁定岗位或班次适用岗位。
- 核心变量是 `y[(employee_id, date, shift_id, position_name)]`，表示某员工在某天某班次某岗位槽位上班；仅为经过绝对保护预过滤后仍可能成立的候选创建变量。
- `work[(employee_id, date)]` 和 `shift_work[(employee_id, date, shift_id)]` 是从 `y` 聚合出来的辅助表达式。
- 自动排班结果写入 `Assignment(source="auto")`；人工锁定班次必须被保留，不能被自动排班覆盖。

建模前只排除单元格自身已可证明不可能的候选：不在职、未入职/离职、请假/不可排、lastday 后、“只能某班次”之外的其他班次、锁定同日冲突、班次不适用岗位、主岗位/有效 Backup 不匹配和锁定岗位不匹配。普通休息/上班需求、希望/避免班次、备注偏好、连续工作、间隔、覆盖和公平性仍由模型处理，不能被预过滤；既有人工锁定若与“只能某班次”冲突仍保留锁定并由排后校验列为需要处理。

求解器会按“员工—当前可排主岗位/有效 Backup 岗位”连通关系识别组件。只有每个需求/预测/锁定项都属于唯一组件，且没有跨组件 TL/升投覆盖、现有全员工作天数 min/max 评分或配置启用的全员 min/max 公平目标时，才顺序求解组件；每个组件均使用从公平账本加载的全局历史基线、原模型逐日逐班次岗位槽位和汇总后的全局分层评分权重。现有全员工作天数均衡评分会令多组件输入以 `global_workload_balance` 自动回退整体；`S08`、`S09`、`S10` 等全员比较目标有效时也必须整体求解，避免改变评分语义。组件有任何一个未完成时不返回局部班表；成功组件汇总后仍只经一次 `ScheduleService._validate_current_schedule()`、欠休/公平账本、评分卡和版本写入链路。

统一求解入口使用 `min(8, CPU 核数)` 个 CP-SAT 工作线程和固定随机种子 `1`；可用环境变量 `LOCAL_SCHEDULER_SOLVER_WORKERS` 覆盖线程数。自动排班建模后会先用规则贪心生成一版参考排班并作为 CP-SAT 初始提示（hint），让第一个可行解就接近完整覆盖；`LOCAL_SCHEDULER_GREEDY_HINT=0` 可关闭该提示。自动排班（同步接口与后台任务）在 `H01`、`H02`、`H03`、`H06` 的惩罚项全部为 0、且已运行至少 15 秒后提前结束搜索，返回 `status = "feasible"`、`termination_reason = "sufficient_solution"`；`S01`（个人需求）未满足时会继续搜索到 90 秒，之后即使仍有未满足的个人需求也提前结束，避免无解偏好拖满预算。两个等待时间分别可用 `LOCAL_SCHEDULER_SUFFICIENT_MIN_SECONDS`、`LOCAL_SCHEDULER_SUFFICIENT_PREFERENCE_SECONDS` 覆盖。候选批次不启用提前结束，仍要求 `optimal`。多线程下同一输入可能得到不同但等价的班表，差异只体现在等价方案的取舍上。

## 规则与诊断

`SolveResult.status` 表示求解终态，`Conflict` 的结构化根因表示业务缺口，两者必须分开解释：

- `optimal`：已找到并证明最优的方案；`objective_gap = 0`。
- `feasible`：已有可用方案，但尚未证明最优；同步接口保留既有写入语义，后台质量锁定流程仍只写入 `optimal`。
- 当存在 `target_staff > 0` 的需求而 CP-SAT 仅得到零条 assignments 的限时中间解时，结果必须是 `incomplete`，不能冒充 `feasible` 覆盖现有自动班表。
- `incomplete`：没有可用方案且计算未完成，不能判断无解；仅当 `termination_reason = "time_limit_without_solution"` 时向用户显示“计算时间不足”。
- `infeasible`：CP-SAT 已证明无解；输入校验未通过时仍可用此状态，但必须以 `termination_reason = "input_validation_failed"` 区分，不能声称已证明无解。
- `failed`、`missing_ortools`、后台 `cancelled`/`interrupted`/`expired`/`stale`：均不代表无解，当前班表保持不变。

每个求解结果可兼容携带 `termination_reason`、`elapsed_seconds`、`objective_value`、`best_objective_bound`、`objective_gap` 和 `model_statistics`。其中 `candidate_preprocessing` 记录候选基线、保留/过滤数量、原因统计、分组模式、组件数与整体回退原因。`baseline_candidate_count` 只代表旧模型会为 `active` 员工创建的变量基线，`input_candidate_count` 与 `input_exclusion_counts` 保留全量输入视角；变量减少率只以前者为分母，两个原因统计可能重叠，不能相加。没有可用方案时目标值与差距为 `null`，不能用 `0` 伪造“已证明最优”。前端只消费后端给出的终态、文案、统计和根因字段，不自行推断。

同步自动排班仅在 `optimal` 或 `feasible` 时写入自动班表；其余求解终态只返回结果，不清空或重算当前班表、冲突、评分、欠休、公平账本和版本。后台任务同样只在 `optimal` 或 `feasible` 且基础版本未变化时写入。

规则默认值定义在 `src/local_scheduler/rules.py`，数据库保存为 `rule_config`。读取规则时通过 `rule_configs_from_rows()` 合并数据库配置与默认值；求解器使用 `rule_enabled()`、`rule_params()`、`rule_weight()`。

绝对保护：

- `H05` 假期与不可排保护。
- `H07` 技能匹配。
- `H08` 每人每天一班。

强约束：

- `H01` 流入量承接。
- `H02` 连续工作上限。本期起始窗口会与唯一上期的当前发布事实拼接，识别跨周期连续工作超限。
- `H03` 班次间隔。本期首个实际班次会与同一上期发布中该员工的末班比较，并使用发布时冻结的精确上下班时间计算跨午夜休息小时；不得用班型顺序代替真实时间。
- `H06` 最低人数。
- `H09`、`H10` 为已停用的历史专项覆盖规则；TL 和升投的当前覆盖只来自各自岗位班次的最低人数。
- `H04` 休息目标与欠休。

软约束：

- `S01` 排班需求优先。
- `S02` 连续工作舒适度。
- `S03` 不拆单休。
- `S04` 不晚到早切换。
- `S05` 为已停用的历史备注班次偏好语法；员工备注原文继续保存和显示，新排班不再解析“偏好班次/避免班次”等旧语法，也不把它迁成无日期需求。
- `S06` 为已停用的历史连休保障规则。
- `S07` 为已停用的历史升投中13专项均衡规则。
- `S08` 周末公平。
- `S09` 班次尽量均匀：按岗位、班次和实际具备资格的人员比较；它是低优先级目标，不能越过最低人数、流入量（启用时）、请假/不可排、锁定、休息间隔、个人需求或人工调整。
- `S10` Backup公平。
- `S11` 班次时段尽量连贯：同一员工相邻两次出勤之间少于 2 个完整休息日时，按精确起止时段惩罚切换；休满 2 个完整休息日后不加惩罚。已纳入排班的指定班次需求可以覆盖该惩罚。周期首个边界只读取通过正式发布与冻结事实校验的唯一上期末班；没有可靠上期时不猜测。

求解阶段只有 `H05`（含入离职日期、请假/不可排和 lastday）、`H07`、`H08` 和锁定班次等绝对保护会阻止变量取值；`H01`、`H02`、`H03`、`H04`、`H06` 通过高权重惩罚尽量满足。`H09`、`H10`、`S05`、`S06`、`S07` 采用兼容式停用：新库默认关闭，迁移会关闭旧库配置，规则设置不提供激活入口；历史备注、冲突与版本快照保持可读。若强约束无法全部满足，求解器仍应产出最佳草案，并由排后校验写入 `severity = "error"` 的强冲突；弱规则写入 `severity = "warning"`。S11 的可观察结果进入求解目标分解和评分卡指标，不另造必须处理的冲突。

规则优先层及同层影响力选项由 `src/local_scheduler/rules.py` 的 `RULE_PRIORITY_LAYERS`、`RULE_WEIGHT_OPTIONS` 唯一提供。层间顺序固定为资格与不可排保护、人手、休息安全、团队公平、员工明确需求、班表体验；renderer 只能展示服务端返回的层、启停能力和较高/适中/较低选项，不得按数值自行重排。`S04` 位于休息层，专门处理晚班后次日早班；`S09` 与 `S11` 位于最低体验层，前者比较人员之间的班次分布，后者比较同一人的短期时段连贯，二者含义不得合并。

排后校验在 `ScheduleService._validate_current_schedule()` 中，负责对自动结果和人工调整后的班表重新生成冲突。大改规则时不要只改求解器，也要同步排后校验和冲突输出。

冲突建议应保留可操作性；`Conflict.metadata` 中优先写入 `rule`、缺口、候选人数、容量或计数等机器可读字段，方便前端展示和后续诊断。

## P1-P10 集成契约

P1-P10 的稳定入口和数据归口如下：

- 排班前健康检查：`GET /schedule/{cycle_id}/preflight`，由 `ScheduleService.schedule_preflight()` 汇总主数据缺失、供需缺口、历史欠休、预测产能、当前冲突预览和推荐动作；不写入班表。
- 岗位范围排班：同步排班、后台作业和候选批次共用 `ScheduleService.position_scope_snapshot()`、`_scope_input()` 和范围内安全写回链路。范围元数据与基础版本共同写入 `schedule_run_config`、`schedule_run_history`、`schedule_job`、`schedule_candidate_batch` 和 `schedule_version`；候选应用与后台完成时会原子重检基础版本，拒绝过期写入。
- Excel 导入预检：`POST /imports/{import_type}/validate` + `POST /imports/{import_type}/commit`，由 `ImportService.preview_import()` 和 `confirm_import()` 复用原有保存函数；旧的 `POST /imports/{import_type}` 直导能力保留。`POST /exports/request_template` 按周期和 `position_scope` 生成版本化标准个人需求收集表（当前 v2.0）：工号、姓名、花名、主岗、原生日期和隐藏员工 ID 受保护，日期格只开放留空、休息、上班、年假、其他假期，以及该员工当日适用的班次名；班次名只表示想上该班次，不表示“只能”，备注独立自由填写。模板版本、周期、岗位范围、身份列、原生日期或未知非空选项异常时 `request_collection` 预检返回“需要处理”；旧 v1 标准表不按新语义解析，必须重新下载。标准表空白格不提交也不清除，同一人员日期仅在非空新值时新增/修改，只有明确撤回内容才把原事项标为已取消；预览逐项返回 `action = add|update|withdraw|unchanged`，提交按包含采用状态和修订号的预览指纹防止过期覆盖，范围外需求保持不变。年假、其他假期、培训、不可排和 `lastday` 在确认导入后直接进入排班输入；休息、上班和班次名从待决定开始，只有已纳入排班才进入求解、检查与公平口径。排班人在班表现有事项流程中补充“其他假期”的具体类型，员工不面对冗长假期列表。旧库普通希望迁移为已纳入排班以保持升级前含义。预览和提交的 `impact_summary` 均返回岗位范围内 `request_status_summary` 与 `request_status_rows`，后端状态为 `has_request`、`no_request`、`unrecognized`。
- 人员名单导入：有效人员行中的新主岗自动建档并启用，同名已有岗位的 CPD、人数、流入量校验和启用设置保持不变。成功提交导入后，由 App 通知保留的岗位页在下次活动且无草稿时更新；普通导航返回不额外刷新。标准需求表允许选中并填写日期格和备注，固定身份、日期表头与隐藏信息继续保护，初始焦点落在首个填写格；新增或启用的适岗班次只在重新导出的工作簿中更新，不向已下载文件实时同步。
- 个人需求取舍：周期与需求页复用 `GET /requests/{cycle_id}/workflow` 的服务端摘要、日常语言行和允许动作；默认只显示必须遵守数、待决定数和一个主动作，详情仍在原面板内展开，关闭后把焦点还给摘要主动作。`PATCH /requests/{cycle_id}/{request_id}/decision` 只接受普通希望的“待决定 / 已纳入排班 / 暂不采用 / 已取消”，其中“待决定”只用于刚完成取舍后的原位撤销，并以行级 `write_guard` 在 `BEGIN IMMEDIATE` 内拒绝过期决定；`GET /requests/{cycle_id}/{request_id}/history` 按需返回自动记录的时间、绑定工作版本和修改前后。现有 `GET /requests/{cycle_id}` 继续只返回当前会用于排班的事项，避免旧前端把待决定内容误当成已生效规则。前端不得根据原始类型重建“必须遵守/希望尽量满足”语义，也不得在首屏展示工作版本或指纹。
- 预测修正：`PUT /forecast/{cycle_id}/corrections` 只保存确认后的修正百分比；`forecast_interval` 同时提供原始、修正后有效预测和应配人数。有效预测以原始预测乘以修正系数并保留四位小数，应配人数始终取人工最低人数与按 CPD 向上换算人数的较大值。重复导入在预检中明确选择保留或重置同键修正，版本快照保留原始预测、修正百分比和有效预测。
- 自动排班评分卡：`ScheduleScoreService.build()` 是唯一评分计算入口，结果由 `schedule_scorecard.scorecard_json` 持久化，自动排班、排后校验、锁定和人工调班后统一刷新。
- 冲突根因分析：结构化根因写入 `schedule_conflict.metadata_json`，核心字段包括 `root_cause_category`、`required_count`、`assigned_count`、`gap_count`、`excluded_candidates`、`repair_options`、`explain_text` 和 `next_best_action`。
- 人工调班候选人：`POST /schedule/{cycle_id}/candidates` 使用当前班表、请求索引、岗位/Backup、休息间隔、公平性和冲突行评估候选；默认 `respect_locked = true`。
- 调班影响预览与应用：`POST /schedule/{cycle_id}/adjust/preview` 只使用 `_PreviewScheduleRepository` 模拟，不写入 `schedule_detail` 或 `schedule_change_log`；`/adjust/apply` 复用同一 preview 口径后写库，并刷新冲突、欠休和评分卡。
- 局部重排：`POST /schedule/{cycle_id}/local-reschedule/preview` 与 `/apply` 由 `ScheduleService.local_reschedule_preview()` 和 `apply_local_reschedule()` 编排；预览用 `_PreviewScheduleRepository` 模拟，求解仍走 `Scheduler.solve()`，排后风险仍走 `_validate_current_schedule()`，应用只写 preview 返回的 `changed_cells` 并记录 `schedule_change_log`。
- 批量固定与人员生效：`POST /schedule/{cycle_id}/batch-items/preview` 先返回未来已排安排、锁定冲突和直接缺口；`/apply` 只在无锁定冲突时写入。固定班次复用人工调整并默认 `is_locked = 1`；请假、培训、不可排和“从此日期起不排班”写入 `schedule_request`，培训首期按整班不可排；转岗复用 `position_assignment` 的生效日期。应用不会删除既有班表，而是重算冲突、欠休、评分并创建版本和变更记录。
- 请假影响与弹性支援：`GET /schedule/{cycle_id}/leave-impact` 只读取从指定日期（默认当天）到周期结束的影响，返回后端判定的直接补位、连锁调整、锁定冲突或无候补。候补和弹性支援均由后端检查在职/生效日期、请假、锁定、班次重叠、休息、岗位和人员 Backup；弹性支援只是非约束建议，不计入正式覆盖，也不自动改班。
- 独立值班表：`/schedule/{cycle_id}/duty-rosters` 的建立、保存、预览、发布、锁定、`/assignments/edit` 单格增员/减员/替换和 `/exports/duty_roster` 导出只读用正式班表作为候选来源；单格编辑由服务端原子校验正式版本、候选资格、方案排除、请假/不可排、重复、人数上限、连续天数与锁定状态。候选须有完整覆盖值班窗口的正式工作班次。值班角色名是方案自身的业务文本，不映射人员 Backup。正式班表版本变化会令值班方案过期，必须重新预览后发布；值班记录不会改变正式覆盖、成本、欠休或公平账本。
- 规则设置：`GET /rule-settings` 同时返回可见规则、三模板、固定优先层和同层影响力选项；模板仅保留“日常平衡、保障人手、优先照顾员工需求”。`POST /rule-templates/preview` 从规范默认值生成完整草稿且不写库；renderer 单击模板只替换本地草稿并提供撤销，不弹确认，也不得丢弃未保存自定义草稿。`PUT /rule-settings` 才原子保存规则与模板来源；草稿只要偏离模板完整配置就保存为自定义。旧模板 ID 不回退冒充“日常平衡”，只按现有规则值显示为自定义。
- 规则运行边界：自动排班通过 `_load_input()` 读取服务端已保存规则；同步排班、后台作业、候选和局部重排均复用同一输入事实。任务/候选启动时冻结模板、规则、日期规则和上期依据快照，相关输入变化会使旧结果过期；保存设置只影响下一次启动，不改写运行中快照、现有班表或历史版本。日期格式、人员显示和窗口尺寸属于本机偏好，不进入规则或排班快照；电脑资源与人员安排是班表生成的本机偏好（`scheduler:generation-preferences`），同样只影响下一次由班表页发起的生成，不随设置备份导出或恢复。
- 设置备份：`POST /settings-backups/export` 只导出设置页可见配置、完整规范化规则及主题/窗口尺寸，不包含员工、周期、班表或历史；当前格式为 v3。`/preview` 负责版本迁移、白名单规范化、内容摘要和设置基线，`/apply` 只应用同一份预览结果并在一个服务端事务内写入显示、日期规则和排班规则。本机偏好由 renderer 在服务端成功后逐项恢复并报告可重试失败；renderer 只经 Electron 文件对话框和 API 使用备份，不读取 SQLite。v1/v2 备份中的节假日日期和名称迁移为法定节假日、按平时安排；旧统一小时成本与倍率只产生可见警告并被忽略。排班输入发生变化时沿用规则运行边界：旧任务与候选证据保留但过期，必须重跑后才能继续应用。
- 规则模板与评分：`ScheduleService._refresh_scorecard()` 会优先使用本次自动排班的 `schedule_run_config.rule_snapshot` 和 `template_snapshot_json` 计算评分卡，避免后续切换模板后旧班表的评分说明漂移。
- 跨周期公平账本：`ScheduleService.refresh_fairness_ledger()` 先重算当前周期 `rest_debt`，核对其逐日明细及还休匹配，再按 `cycle_id + employee_id` 重建 `fairness_ledger`，字段包括 `total_work_days`、`weekend_work_days`、`night_shift_count`、`backup_assignment_count`、`single_rest_count`、`consecutive_work_max`、`request_total`、`request_satisfied`、`request_satisfaction_rate`、`rest_debt_delta`、`rest_debt_cumulative`、`burden_score`、`fairness_score`。
- 逐日欠休与还休：`rest_debt` 继续保存 H04 的员工 × 7 天区段汇总，`rest_debt_detail` 是同一账目的逐日凭证；新的欠休日期取区段内超出允许工作天数的实际工作日。`leave + 还休` 请求仅在当天未被排班时，按员工“最早未还先还”匹配一条更早的欠休并保存真实还休日期；匹配只在排班/账本刷新时截至该周期执行，读取旧周期不会提前落入未来还休。还休请求被删除或同来源重导入时，原明细会恢复未还后再按新请求匹配。历史聚合行缺少可核对日期时保留为 `legacy_open`（待核对欠休）或 `legacy_unverified`（已有旧汇总还休）明细，不伪造日期，也不自动把待核对欠休抵扣到新还休请求。
- 逐日欠休 API：`GET /rest-debts?detail=true&through_cycle_id=...` 返回截至所选周期的明细，含姓名、花名、周期、欠休日期、真实还休日期和备注；旧的汇总读取口径仍可通过不带 `detail` 的 `/rest-debts` 使用。
- 公平账本 API：`POST /schedule/{cycle_id}/fairness-ledger/refresh` 手工刷新当前周期；`GET /schedule/{cycle_id}/fairness-ledger` 返回当前周期账本；`GET /fairness-ledger/ranking?through_cycle_id=...&include_inactive=...` 返回跨周期排行；`GET /fairness-ledger/employees/{employee_id}` 返回员工明细。
- 公平账本与求解：`ScheduleService._history_stats()` 优先读取历史 `fairness_ledger`，并对缺失账本的历史周期从 `schedule_detail` / `rest_debt` 回填；solver 通过 `ScheduleInput.history_stats` 把历史工作天数、周末、晚班、Backup 和累计欠休纳入公平目标。候选员工仍只使用 `status == "active"`。
- 公平账本与评分展示：`ScheduleScoreService.build()` 优先读取本周期 `fairness_ledger` 计算周末、晚班、Backup、个人需求和欠休人数，并在 `metrics.fairness_ledger_rows`、`metrics.cross_cycle_fairness` 中返回账本摘要；前端“公平与欠休”展示当前周期账本、跨周期排行、员工明细、欠休累计及截至所选周期的逐日欠休记录。前端只做搜索、筛选、固定排序和状态样式，不重新计算欠休或还休归属。
- 公平账本导出：`POST /exports/fairness_ledger` 未传 `version_id` 时先刷新当前账本再导出“公平账本”工作表；传入 `version_id` 时导出该版本的 `fairness_snapshot`，旧版本缺失快照时按版本班表回算。综合导出会在“公平性统计”工作表复用同一账本字段。离职员工历史行保留，默认排行不包含离职员工，勾选包含离职后可查看。
- 版本管理：`schedule_version` 保存版本元数据、规则模板快照、评分卡快照、冲突快照、公平账本快照和人力策略快照；`schedule_version_assignment` 保存版本班表明细。人力策略快照包含三档策略及本次使用的日期类型/节假日人数倾向，保证后来调整设置不会改写历史版本的额外人力、总工时和日期口径。当前班表仍以 `schedule_detail` 为准，版本表只追加快照，回滚会基于目标版本生成新的 rollback 版本，不覆盖历史版本。版本快照目前不承载逐日欠休明细；回滚后以恢复的当前班表重新核对未还欠休，同时保留已有还休凭证；恢复的班次必须按回滚当时的上期正式发布重新生成冲突，不复用目标版本的旧跨周期冲突。新版本还保存本次跨周期检查状态、上期周期、发布、版本、冻结事实指纹和适用于缺失/歧义状态的上期依据指纹，供后续追溯。
- 跨周期权威来源：在所有早于本期的周期中，先按最晚结束日期确定唯一上期；同一结束日期出现多个周期时视为不唯一。只有该上期 `schedule_publication` 的最新事件不是撤回，且冻结事实通过字段、日期范围和 SHA-256 指纹校验时，才参与 H02/H03。没有上期、上期不唯一、缺少发布、已撤回或事实损坏时，都不借用 `confirmed`、当前工作版本或导出文件，继续按既有本期规则运行。
- 跨周期同源与过期保护：同步自动排班、后台作业、候选、人工调班预检、局部重排和批量固定事项均从 `ScheduleService._load_input()` 或同一上期事实入口获得依据；solver 与统一排后校验不各自查库，renderer 也不复制判断。服务端写入指纹由本期 `base_version_id` 与上期依据指纹共同组成；人工调班、局部重排和批量事项 preview 原样返回，renderer 只在 apply 时带回。同步自动排班、后台任务和候选在启动时冻结同一依据。所有 apply/结果写入先用 `BEGIN IMMEDIATE` 取得 SQLite 写锁，再原子重检；任一依据变化都返回业务可读的过期原因和重新生成动作，当前班表、冲突、评分、欠休、公平账本与版本保持不变。旧客户端未带 preview 指纹时兼容为服务端即时重做预览；旧 worker 结果缺少上期字段时使用任务启动时已经持久化的服务端依据，不允许前端补算。
- 版本 API：`GET /schedule/{cycle_id}/versions`、`GET /schedule/{cycle_id}/versions/{version_id}/matrix`、`POST /schedule/{cycle_id}/versions/compare`、`POST /schedule/{cycle_id}/versions/{version_id}/rollback` 是版本查看、矩阵、对比和回滚入口；自动排班、人工调班、Excel 调班导入和局部重排 apply 会生成版本。
- 正式发布与员工交付：`GET /schedule/{cycle_id}/publication` 由服务端返回 `draft`、`published`、`changed_after_publication` 或 `withdrawn`，并分别给出当前工作版本与员工执行版本；renderer 不自行比较推断。`POST /schedule/{cycle_id}/publications/preview` 生成绑定当前版本和最新发布事件的业务摘要、简报与 `write_guard`，`POST /schedule/{cycle_id}/publications` 只允许在 `BEGIN IMMEDIATE` 写锁内核对仍为当前的版本与发布依据后追加发布/重发，同时为版本中每位已排员工冻结独立交付件。`POST /schedule/{cycle_id}/publications/{publication_id}/withdraw` 只追加撤回事件；`GET .../deliveries` 可追溯任意历史发布交付，`POST .../deliveries/status` 只允许对当前执行发布按 `pending -> delivered -> confirmed` 顺序追加事件，重复状态不重复留痕，跨级或倒退整体拒绝。版本或发布依据变化统一返回 `409`，失败不修改班表、发布历史、交付、冲突、评分、欠休、公平账本或版本；回滚生成新版本后必须显式重新发布。
- 实际出勤异常：`POST /attendance-exceptions/{cycle_id}/preview` 与确认接口、`POST /imports/attendance/validate|commit` 共用 `AttendanceService`，只接受“迟到、早退、缺勤、临时替班、计划外到岗”。员工、日期和实际情况共同必填；迟到/早退补实际时间，临时替班补实际到岗员工，计划外到岗补岗位和班次。“还需补充什么”只留在预检错误行，正常出勤和无效行不落库。确认记录冻结当时当前未撤回发布、版本、原计划与发布指纹；发布变化后旧预检以 `409` 拒绝，既有记录仍绑定原发布并可经独立预览执行改正或撤销。重复且相同的事实不重复新增，不同内容不得借导入覆盖。所有登记、改正、撤销均只写 `attendance_exception` 及其只追加事件，不写班表、正式版本、冲突、评分、公平账本、欠休或未来需求。
- 出勤差异读取与导出：`GET /attendance-differences/{cycle_id}` 按员工、岗位及日期返回仍有效的五类确认记录；员工筛选同时匹配原计划员工与实际替班员工，岗位筛选同时匹配原计划岗位与实际岗位。列表、当前范围的差异数量、至少两项差异集中的日期/岗位及 `POST /exports/attendance_differences` 均直接复用 `AttendanceService.differences()`，不由 renderer 或导出器另算。`GET /attendance-differences/{cycle_id}/{exception_id}` 返回同一原计划、实际事实及登记/改正历史。所有原计划取自记录确认时冻结的正式发布事实，后来重发或调整工作班表不改变历史对照；撤销记录、预检无效行和默认按计划出勤均不进入列表。读取与导出不写出勤、班表、发布、冲突、评分、公平账本、欠休或需求表，响应和工作簿不提供责任、表现、缺口或未来规则推断，也不要求普通用户理解内部版本。
- 线下补班/换班登记：`POST/GET /schedule/{cycle_id}/adjustment-requests` 只在当前正式发布与工作版本一致时登记线下事实；补班允许同一日期/班次/岗位缺口登记多人，换班必须冻结双方正式班次并确认双方已沟通。`POST .../{request_id}/preview` 复用服务端候选、人工调班排后校验、评分、公平与欠休口径，返回普通语言结论和按需展开的影响；登记、暂不采用、取消或动态过期均不写班表。`POST .../{request_id}/apply` 必须带回预览指纹，并在 `BEGIN IMMEDIATE` 内重检发布、工作版本、目标缺口、双方班次和锁定项；成功只创建一个 `manual_adjust` 工作版本，不自动发布，原正式发布与员工交付记录保持不变，后续重发继续按员工班次事实决定谁需要再次确认。
- 首页观察与班表检查摘要：`GET /schedule/{cycle_id}/view-summary` 是两页共用的只读服务端事实接缝，不补建基线版本、不写数据库。`purpose=execution` 固定绑定当前未撤回发布及其执行版本，禁止指定其他版本；撤回或未发布时返回 `no_execution_publication`，绝不借用 `schedule_detail` 或当前工作版本。`purpose=version_check` 默认绑定当前工作版本，也可用 `version_id` 明确读取历史版本；没有工作版本时返回 `no_working_version`，历史版本始终只读。
- view summary 请求与字段口径：请求身份由 `purpose + cycle_id + week_start + week_end + version_id + publication_id + position_scope` 组成并返回服务端指纹。响应只使用服务端确定的周期/周边界、来源版本、发布记录、冻结岗位范围与排班模式，并返回按日期、班次、员工组织的已排数量、计划工时、缺口、冲突、严重度和就近动作。已发布版本的工时优先使用发布冻结上下班时间，未发布版本才使用当前班次定义并显式标注 `hours_basis`；跨日工时、覆盖、资格、缺口和风险不得由 renderer 重算。
- view summary 响应身份：renderer 发起请求时冻结用途、周期、周、目标版本和岗位范围；结果返回后必须逐项核对 `request_identity` 及指纹，只接受当前仍需要的响应。工作版本、所选历史版本、周或岗位切换会使旧请求失效；迟到响应不得覆盖新上下文。重新读取时保留上一份有效结果和稳定几何，错误保留日期、版本与岗位上下文并提供就近重试。
- 候选方案：`POST/GET /schedule/{cycle_id}/candidate-batches`、候选详情/矩阵和 `POST .../plans/{plan_id}/apply` 提供覆盖、精简用工、公平、偏好四份只读候选。每份候选由后端 Preview/scorecard 计算缺口、总带薪工时、排班人次、偏好满足率及员工周末/夜班变化；前端只展示，不重算。候选生成不产生四个版本，锁定记录保留；基础版本变化或应用时的原子重检失败均会拒绝应用，成功应用只创建一个正式版本。
- 版本对比：`compare_versions()` 输出 `changed_cells`、`added_assignments`、`removed_assignments`、`employee_level_diff`、`date_level_diff`、`score_delta`、`conflict_delta`；当前没有单独的 `fairness_delta` 字段，公平差异需要通过版本公平账本导出或后续功能补充。
- 指定版本导出：最终班表、冲突报告、现有模板样式导出、整包工作簿和公平账本导出都支持 `version_id`；主数据删除会检查 `schedule_version_assignment`，避免历史版本引用员工或班次后被误删。人员删除先经 `POST /employees/delete-preview` 说明可安全清理的个人 CPD/无业务量公平账本与不可删除的历史引用；有历史引用时保留人员并引导填写离职日期。
- diff 口径：调班 preview 与局部重排 preview 都必须返回 `score_before`、`score_after`、`score_delta`、`conflict_delta`、`changed_cells` 和服务端 `write_guard`。调班还返回 `new_conflicts`、`resolved_conflicts`、`unchanged_conflicts`；局部重排还返回 `conflicts_before`、`conflicts_after`、`unchanged_cells` 和 `recommended_apply`。
- renderer 诊断与流程展示层契约：冲突、公平与欠休、评分卡、导入预检、候选方案和导出页只消费现有 API 与持久化结果，不在前端写入新的评分、冲突、账本或导出语义。排班任务状态区直接展示 job `result` 返回的终态、耗时、目标差距和 `conflicts` 中的结构化根因/下一步，不从班表或候选数据自行推断。候选缺口、总工时、排班人次、偏好满足率及员工周末/夜班变化全部由后端返回，前端只做比较、筛选和状态样式。severity/rule/root_cause、异常员工、筛选分组、空状态、加载状态和结果摘要均为前端派生展示；`score_delta` 只来自调班 preview、局部重排 preview 和版本对比，不向 `/schedule/{cycle_id}/scorecard` 新增字段。导入仍保持 `validate -> commit`，导出仍保持 `chooseExportPath -> POST /exports/{export_type}`。
- 出勤差异页契约：检查区的“出勤差异”只回答实际出勤与当时正式班表哪里不同。首屏固定为一句页面说明、一个服务端结论、一张差异表和唯一主动作“登记异常”；Excel 导入、当前筛选导出为次级操作，原因、备注和修改记录从所选行按需展开。员工、岗位、日期筛选直接请求 `/attendance-differences/{cycle_id}`，列表、结论、详情和导出均不在 renderer 重算。手工登记、Excel 导入、改正和撤销继续使用先检查再确认及过期保护；页面不展示责任、表现、内部版本或技术状态。冲突页只说明规则问题，公平与欠休页只说明长期分配，首页和班表不增加出勤入口、摘要或计数。
- 人力方案临时比较：`POST/GET/DELETE /schedule/{cycle_id}/staffing-comparisons`、取消和按比较项读取详情只在内存及任务临时文件中保存本次会话结果，统一复用现有预测、岗位需求、可用性、岗位范围、规则、班表输入和求解器。服务端返回普通语言总判断及当前情况、最多两个临时方案的剩余缺口、缺人位置、安排变化人数和新增必须处理问题；工作量与成本只在详情接口按需返回。来源指纹或岗位范围变化后只返回“数据已变化，请重新比较”。成功、失败、取消、未完成、无结果、过期及丢弃都不写人员、需求、锁定、规则、班表、版本、发布、公平或欠休，也不提供保存、命名、所有者或应用接口。

锁定班次的当前保护口径：

- 自动排班不覆盖 `is_locked = 1` 的记录。
- 调班 preview/apply 默认拒绝覆盖或清空锁定记录并返回 409。
- `force=true` 是显式高风险覆盖通道，必须写入带 `高风险` 和 `force=true` 的 change log；前端默认仍按尊重锁定项发起。
- 局部重排不提供 force 覆盖锁定项；`include_locked` 只控制 preview 的 `unchanged_cells` 是否展示锁定项，不代表允许改锁定项。
- 人员离职/不可排从所选日期当天起生效；转岗后原岗位只在人员页 `backup_capability` 仍启用该岗位时可作为支援候选，值班业务标签不参与此判断。人员 Excel 导入在当前周期存在时也会在 validate 阶段展示离职日期对未来安排、锁定项和直接缺口的影响；确认导入保留原安排，只记录冲突和版本。

局部重排当前保护口径：

- 范围外员工/日期会作为 `LockedAssignment(shift_id=None)` 冻结，并追加 `local_reschedule_freeze` 不可排请求。
- 范围内锁定班次始终冻结；默认 `preserve_manual_adjustments = true` 时人工调整也冻结。
- 请假/不可排、lastday、每人每天一班、岗位/技能/Backup、班次间隔、连续工作、最低人数、流入量和关键覆盖仍由 solver 与排后校验共同处理。
- `objective_mode` 只在局部重排输入上临时调整软规则权重，不能替代全局 `rule_template`；全局模板继续来自 `rule_config` 和 `app_config.rule_template`。

强规则不可完全满足时，求解器可能仍返回 `optimal` 或 `feasible` 草案，再由 `_validate_current_schedule()` 生成 `severity = "error"` 的业务可读冲突。验收脚本应检查冲突报告质量，不应只用 `infeasible` 状态判断诊断是否成功。

## Renderer 交互与本机偏好

> 术语约定：界面把正式发布操作称为「确认班表」，把员工交付称为「通知员工 / 回执」，把 withdraw 称为「取消确认」，把 warning 级别的冲突统一称为「弱提示」；后端、路由、数据表和类型仍沿用 `publication` / `publish`、`delivered` / `confirmed` 命名。renderer 仅在展示层用 `utils/terminology.ts` 与 `businessText` 统一服务端文案（包括历史遗留的「正式班表」「正式执行」「正式口径」「软约束 / 硬约束」「OM」等），不改变接口语义。

- 工作区与路由：侧栏只暴露五个工作区——首页、排班（周期与需求 / 班表 / 导出）、值班表、检查（冲突 / 公平与欠休 / 出勤差异）、基础数据（基础配置 / 人员管理）；设置与查找/教程固定在底部。`PAGE_KEYS` 仍是全部真实路由与页面标题的唯一来源；工作区页签由 `WorkspaceTabs` 统一渲染在顶部栏，页面内部不再增加同级页签。`WORKSPACES` 决定页签顺序、默认页和流程序号（排班三步显示 1/2/3）。点击工作区沿用原离开检查与保留页状态；选择子页面不改变工作区的选中态。`Ctrl+K` 的查找仍按真实页面返回，回车后打开对应工作区页签。
- 周期导航：顶部栏用 `CycleNavigator` 取代单一周期下拉：上一期/下一期箭头按开始日期逐期切换；当前周期按钮打开可搜索的周期列表（按年分组，标出当前周期，支持名称/日期/年份搜索，回车选择首项）；无周期时隐藏导航，数据尚未加载时不显示“共 0 期”。列表中的选择与切换沿用 `requestCycleChange` 的未保存草稿确认；周期切换后仍重建对应周期页面。新增/管理周期仍通过「周期与需求」完成。
- 首次导览：首次连接成功后，`WorkspaceHelp` 在首页打开「排班入门」，本机键 `scheduler:workspace-guide:v2` 记录已看过。首页欢迎卡说明流程，之后的步骤自动切换真实页面并聚焦关键操作（导入需求表、需求总览、生成与改班查表、复核确认、检查、值班、导出）；本轮页面尚未出现目标时回退到页面标题或居中说明。已访问过周期（`cycles.length > 0`）时使用完整流程导览，否则使用较短的“基础配置 → 人员管理 → 周期与需求”导览。教程只解释与聚焦，不提交业务操作；界面自动切换目标页时仍走原导航与未保存草稿确认，用户取消则原地停留。侧栏「使用教程」支持重播；在非首页可切换「本页用法」，本页步骤只使用当前页可见锚点。`Ctrl+K` 查找仍按页面任务命中。
- 没有周期时，首页按配置岗位、准备名册、创建周期的顺序提供入口。依赖周期的页面通过 `CycleRequired` 引导创建或选择周期（优先聚焦顶部周期导航），导出页仍可备份设置。首个周期直接显示原创建表单。已有周期后恢复正常工作区和首页的到期进度视图。新增人员、岗位、班次时进入编辑并聚焦新增行。为显示新员工，新增人员会清空搜索并恢复全部人员范围。
- 视觉与字体基线：界面统一使用 Windows 自带的 `Microsoft YaHei UI → Microsoft YaHei → Segoe UI Variable Text → Segoe UI → sans-serif`，中英文都由同一字体渲染，不打包字体文件，也不引入 Noto Sans SC、PingFang SC 等因机器而异的字体；`--font-family-mono` 与主字体同源，技术字段和快捷键不再出现第二套字形。正文 13px、最小字号 12px，字重只用 400/700（微软雅黑 UI 只有常规和粗体，原 500/600 统一并到 400/700，避免中英文粗细漂移）；原生 `<strong>/<b>` 归一到 700，`<small>` 归一到 12px，避免在粗体表头里被提升到 900 或缩成 9.6px。禁止使用 10/11px 或 650/750/520 等合成字重，也不要在根节点强制 `antialiased`；表单控件、Ant Design 表格、闪屏和 Tailwind 都读取根节点字体 token，禁止新增字体族、`@font-face` 或组件级 `font-family`，由 `renderer-style-contract-check` 守门。新增界面优先使用已有字号、颜色、圆角、阴影 token，不引入新的独立字体体系。

- 岗位页工时预览的等待状态只占原结束时间单元格，不临时增删反馈行；错误、旧班次确认及必要说明仍显示。岗位班次人数编辑在本地改值前拒绝已填写的最高人数小于最低人数，保留原值并使用现有 toast 提示；最高人数留空的既有含义和后台保存校验不变，从空上限步进时以当前最低人数为有效起点。
- 首页与班表职责：`OverviewPage` 先回答“本期进行到哪、下一步做什么”，再承接执行与员工回执。顶部 `overview-flow` 由服务端的个人需求摘要、预检、版本、确认状态和值班方案组合出四步进度（准备需求 → 生成班表 → 检查 → 确认）与唯一的下一步主按钮；步骤卡片可点击进入对应页面，值班和导出作为紧凑快捷入口。首页是只读汇总，不重算业务、不补建基线版本、不补造状态；仅有 `created_by_action = "baseline"` 且零排班的“初始版本”不算已生成班表。确认班表后保留下方执行区（问题队列、最近确认记录、员工通知与回执），未确认时用紧凑提示说明确认后可查看执行与回执，不再用大面积空状态冒充内容。执行区只把员工级问题、人员缺口和回执待办放进“本周需处理”，周期级提示（班次分布、跨岗支援等无员工定位的提示）单独汇总并链接到检查页，不提供“将定位”或单日日期；问题超过 4 条时提供“查看全部”，避免计数与可见条目不一致。顶部步骤 3 的冲突数明确标注“全周期 · 按当前工作版本统计”，执行区标注“本周 · 来自当前已确认班表”，不混用两个口径。`SchedulePage` 仍只保留一个主班表，负责生成、调整、复核和确认当前工作版本，并通过按需“本版本检查”就近处理当前工作版本或明确选择的只读历史版本；首页不承载工作版本编辑上下文，班表不复制首页执行摘要。
- 班表「专注看表」只折叠顶部生成/范围命令区，计算、只读、失效与需求待决定提醒继续显示；复核区仍位于查班工具栏上方。超过一周时按周期起始日分段，周期末周可不足七天，选周和翻周共用 `changeWeek`。清除员工筛选沿用原定位恢复路径。
- 班表顶部工作区：当前班表上下文只显示工作版本动作与时间、排班数和岗位范围，并追加一行确认状态（尚未确认 / 确认后有改动待重新确认 / 已确认且通知与回执进度）；跨岗支援人数沿用预检结果，悬停或聚焦才显示名单，历史版本不显示当前人员能力。右侧保留「生成多个方案」「直接生成」与当前生成偏好摘要；电脑资源与人员安排改到「设置 → 排班生成」维护（本机偏好，见下条），「去设置」会请求设置页直接打开「排班生成」页签，后台兼容旧 quiet 作业。需要确认、重新确认或记录员工通知/回执时，页头确认动作是唯一主按钮、生成动作降为次要；空班表时命令区不再重复“当前班表/尚未生成班表”和生成按钮，只保留岗位范围与跨岗支援，生成主动作只出现在空状态卡。顶部不再常驻评分卡，也不再把“正在编辑 / 版本下拉 / 评分”绑在一起。历史版本、候选方案与本版本检查统一收在 `ScheduleReviewWorkspace`：历史版本以时间线展示，选择历史版本自动请求服务端对比并显示改动摘要，恢复仍只生成可追溯的新 rollback 版本；评分明细只在本版本检查中按需展开，历史版本名称不再拼接分数。候选比较、批次状态、只读矩阵与确认应用链路保持原语义。复核对账单不再用“本周问题数”和“全周期问题数”互相比较：只区分本周具体问题与周期级提示（班次分布、跨岗支援等），后者不标记到单日单元格。
- 设置页的排班生成偏好：`SettingsPage` 在「显示偏好」「排班规则」之后增加「排班生成」页签，用与显示设置一致的卡片单选维护电脑资源（推荐 / 优先完成）和人员安排（尽量少用人 / 推荐配置 / 更多保障）。偏好只保存在本机 `scheduler:generation-preferences`（`utils/generationPreferences.ts` 负责校验与读写），保存后班表页的「生成多个方案」「直接生成」在发起时读取；它不写服务端规则快照、不改已有班表和正在运行的任务。未保存修改纳入设置页 dirty 与离开确认，导入设置备份前仍需先保存或撤销；保存失败时显示真实错误，不伪装为服务端保存。班表页的偏好摘要「去设置」通过本机一次性键 `scheduler:settings-section-request` 请求设置页激活后切到「排班生成」并立即清除该键。
- 班表单元格改班：点击矩阵单元格直接弹出「调整班次」，首屏只保留当前班次、相关需求提示、可选班次（含「休息」）、影响预览和确认动作。选中目标后立即请求 `/schedule/{cycle_id}/adjust/preview`，展示岗位变化、新增/消除冲突与影响说明（评分变化只留在服务端风险文本中，不进入首屏指标）；确认后才调用 `/adjust/apply` 并携带预览 `write_guard`。当前班次锁定时首屏只保留一条“已锁定，解锁后才能改班”提示与「解除锁定」，不渲染不可选班次网格，也不在「更多信息与操作」重复解锁；解锁后才出现班次选项与锁定入口。找人替换、补班/换班登记与完整冲突列表收进「更多信息与操作」。行内不再默认平铺当前对象标签、补班/换班登记和操作结果，只有实际存在相关登记或冲突时才出现对应入口。
- 确认与通知面板：`SchedulePublicationPanel` 在已确认态把标题改为「员工通知与回执」，底部显示“已记录 x/y 已回执”与「完成」，把「取消确认」收进「管理已确认班表」并说明员工将不再看到该班表；确认预览主按钮按状态显示「确认班表」或「重新确认班表」，取消按钮统一为「暂不确认」，避免与「取消确认」混淆。确认说明、预览标题和服务端简报行均经 `confirmationLanguage` 映射；已确认后自动展开员工记录，搜索与「未通知 / 已通知 / 已回执」筛选保持原语义。
- 班表需求提示与单元格冲突：矩阵可按开关显示来自 `/requests/{cycleId}/workflow` 的需求提示（默认开启，本机记忆），如待决定/已纳入的休、班次意愿和请假/不可排；提示只作对照，不改变原班次、锁定、拖拽或保存语义，待决定项在复核区给出去向且不阻塞生成。只有具体到员工的冲突才在单元格标出；岗位/班次分布等周期级提示只进入本版本检查和冲突页，避免某一天所有单元格重复显示“弱提示”。排除 baseline 后无工作版本时，不渲染全为“休”的假矩阵，改为带下一步的空状态（先核对需求、生成多个方案或直接生成、生成后复核确认）；历史版本无班表时同样给只读空状态。
- 班表空状态与输入阻塞：空状态只保留标题、一句说明、实际存在的阻塞/待决定提示与主动作，不再重复顶部已有的当前周期信息和 1/2/3 步骤。`preflight.status = "blocked"` 时顶部「生成多个方案」和「直接生成」都必须禁用并给出原因，空状态主按钮按首个阻塞问题的 `code` 直达对应页面（缺在职员工→人员管理；班次/班次岗位/岗位班次人力/预测 CPD→基础配置；未识别需求或其他周期输入→周期与需求），不再让用户点一个必然失败的生成。警告区保留服务端 `title`/`message`，并追加服务端 `action` 作为“下一步”，例如“班次不支持需求岗位”会明确说明到班次配置勾选岗位或调整需求班次；按钮文案按问题细化（如「去配置班次岗位」）。空状态的「复核与版本」只在存在可用候选（进行中批次，或至少完成过一份方案）或真实历史版本时出现；失败/中断且无已完成方案的候选批次不占用首屏，避免旧的“候选生成被服务中断”压过真正的输入阻塞。
- 检查页的呈现职责（统一收在“检查”工作区的三个页签）：冲突页先明确“有没有强冲突”，没有强冲突时用正常结论说明；弱提示按规则/类型分组（如 S03 不拆单休、S09 班次尽量均匀、S10 跨岗支援公平），组头显示数量与影响范围，展开后再逐条选择并复用 `ConflictRootCausePanel` 的原因、影响、下一步和“标记已线下处理”语义。不能为了视觉整齐删掉弱提示证据，也不能把 34 条同类提示平铺成无法判断的列表。公平与欠休页先确认“谁需要补休”，再展示分配差异提示：本期欠休为 0 时明确说明“本期无需补休”，分配差异只作参考，不制造待办；保留员工列表、筛选、个人依据和逐日记录，展示层可汇总服务端行但不得重算欠休或还休归属。出勤围绕“实际与原计划有何差异”，保留登记、导入、导出与 `conclusion.text`；已知状态用普通中文，未知状态保留可解释的原始值。
- 导出与设置备份的呈现：导出页改为按用途分组的“导出与交付”目录（班表与交付 / 复核与记录 / 需求收集 / 本机设置），选中内容后在右侧核对当前周期、来源版本和包含内容，再以唯一主按钮“开始导出”完成保存。来源只按接口可确认的当前工作版本或历史版本显示；仅有零排班 baseline 时显示“尚未生成班表”，不把“初始版本”当工作版本，也不允许导出依赖班表的内容；需求模板与设置备份仍可使用。备份导入先显示服务端提供的变化分区、数量和真实警告；文件格式、完整路径和校验信息按需展开，只有“确认本次变化”为主要动作，取消始终可达。分区数量不等同逐字段前后比较，不能在前端补造未返回的变化事实。
- 员工事项入口与用户语言：排班前个人需求只在“周期与需求”以“必须遵守”“希望尽量满足”“纳入排班”表达；经理动作统一称“确认班表”，员工侧只在确认面板以“通知员工”“员工回执”分步记录，当前已确认时从页头进入会直接展开员工记录（确认说明在前、员工清单在后），不再让用户多点一次折叠；员工班表超过 5 人时提供姓名/工号搜索与“全部 / 未通知 / 已通知 / 已回执”筛选及计数，便于在长名单中快速定位并批量核对状态；线下“补班”“换班”只在选中相关班次后的现有调整抽屉出现。默认首页和班表不得为这些事项新增常驻面板、入口、标签或计数区；内部版本、指纹、`only`、提交人、处理人和审批状态不得成为首屏词汇。
- 周期输入与人力比较：“周期与需求”的默认任务是准备本期需求：页头以“导入需求表 / 下载需求模板 / 前往班表”为清晰入口；个人需求默认显示 Excel 式“员工 × 日期”需求总览，可按“需求总览 / 待决定 / 全部事项”切换，待决定项可直接纳入排班或暂不采用，备注随矩阵展示；不再把该矩阵折叠在详情里，也不自行重写“必须遵守/希望尽量满足”的服务端语义。流入量预测默认收为摘要（条数、超上限风险、修正状态），可展开完整表格进行批量修正与保存；不再让 136 行预测压垮首屏。不再提供周期人数表。比较覆盖层按“选择变化 → 查看结论”渐进展开，唯一主动作始终是“开始比较”；当前情况固定第一列，最多两个临时方案；renderer 只展示服务端结论与事实，不比较或重算优劣，不提供保存、命名、删除、所有者或应用。覆盖层拥有唯一纵向滚动容器，结果宽表只拥有横向滚动；打开与关闭沿同一路径成对运动，快速修改取消旧任务，切页停止轮询并丢弃临时结果，返回时保留原页面草稿和滚动位置且覆盖层保持收起。
- 员工事项追溯与短流程：服务端自动绑定周期、当前已确认班表、工作版本、登记/通知/回执时间和变更前后，不要求用户维护沟通渠道或经办身份。员工需求登记、补班/换班登记本身不改班表；先查看服务端结论和影响，再由排班人决定是否采用。应用调整只生成一个新工作版本且不自动确认；重新确认后只让班次实际变化的员工重新通知并回执。
- 候选、局部重排与锁定的用户语言：候选卡、局部重排和锁定确认窗不再输出“参考版本 #N、基础版本、正式版本、评分卡、账本、只读快照”等内部称呼，改用“候选所依据的班表、工作版本、检查记录、锁定保护”等业务表达；确认框说明应用前会核对班表、成功后生成新的工作版本且不自动确认。局部重排与同格替换的预览把变化单元格、冲突与岗位作为主要指标，评分不再作为主要确认文案或确认框中的必读项；评分仍保留在本版本检查的依据区和候选比较中。候选/局部重排/锁定的应用结果与过期错误均按确认语言映射后显示。
- 跨页定位身份：首页进入班表的 `ScheduleHandoff` 必须携带用途、周期、周起止、来源版本、是否当前版本、只读状态、确认记录 ID（后端口径 `publication_id`）、岗位范围、服务端指纹，以及日期、员工、岗位和班次锚点。班表先按该身份恢复周、岗位和版本，再定位同一员工/日期/班次。执行版本或历史版本与当前工作版本不同时，必须说明差异，只提供“在当前工作版本处理”这一安全动作，并重新请求当前工作版本、复核周/岗位/版本身份后再定位；禁止静默换版本、跨确认记录或跨岗位拼接数据。
- 筛选、定位与返回：周导航、员工筛选、“全部员工”清除筛选、矩阵方向、人员详情和目标定位都复用主班表状态源；员工筛选不得改变岗位、锁定或班表内容。进入筛选前保存矩阵锚点，清除筛选恢复原矩阵位置；定位使用日期、员工、岗位和班次共同匹配，并以现有 `280ms` 非纯颜色状态强调。返回首页时恢复首页原滚动位置、已选择问题和展开状态；首页和班表页面会话分别拥有自己的纵向滚动恢复，应用外壳不得成为这两页的第二个滚动写入者。
- 状态保留与条件挂载：首页会话保留周期、选中/展开问题和滚动位置；班表会话保留周期、基础/查看版本、岗位范围、周、员工筛选、矩阵显示偏好、选中单元格、未完成调整上下文和滚动位置。切换子页面时，确认面板、调整抽屉和人员详情等暂时性层随页面成对退场，返回班表保持收起，用户可从原班次或原入口继续；不得把打开状态跨页恢复成遮挡。加载与重新解析只在原位置给出局部反馈并保留旧上下文和几何，不增加页面级 BusyOverlay、常驻刷新或教程。条件内容的 `key` 必须绑定其请求身份；退场期间节点保持挂载，`hidden` 或 `visibility` 不得在 opacity/transform/max-height 退场结束前截断内容，快速反向从当前呈现值继续。
- 后续能力边界：若新能力拥有独立的处理、审批或写入流程，应进入对应业务页。首页最多增加紧凑只读待办入口，班表最多接受带完整身份的准确定位；两页不得为后续能力另建平行状态源，也不得把同一服务端事实再次包装成顶层模式。
- 普通主导航切换只保留本地草稿，不自动保存或重新请求服务端数据。岗位/个人 CPD、人员、设置显示、设置规则、排班生成偏好、节假日、新建周期和岗位需求这八类草稿可在返回页面后继续编辑；切换当前周期、导入和关闭客户端仍使用既有离开确认，删除继续使用既有的可撤销流程，不能因主导航例外而自动提交。设置页切换三种规则模板不弹确认、只替换本地规则草稿并提供撤销，保存前不得写服务端。已访问的保留页在非活动时不得获得焦点、响应交互、启动初始加载、继续轮询或播放动效；待撤销的删除计时也必须暂停。
- 值班表空状态与默认值：无方案时先说明“从本期人员班表为每天挑选值班人员”，用三步卡片解释“选值班时段与职能 → 限定参与岗位和每天人数 → 从本期班表自动排班并均衡”。只有存在真实人员班表时主按钮才是“新建值班方案”；如果当前周期尚无人员班表（包括仅有零排班的 baseline 初始版本），唯一主按钮为“查看人员班表”，前置提示只说明原因，不再重复同一链接。默认值班时段从 `/shifts`（或当前周期班次）选取可用工作班次覆盖的窗口（如早班 08:00–16:00），不再写死 09:00–18:00 导致首次生成无候选人；当前时段无候选人时给出可操作建议。界面优先使用“值班职能/每天人数/参与岗位/排除人员/均衡分配”等业务语言，“姓名分隔符”和“日期样式”等高级项下沉。
- 值班规则分为时段与人数、排除日期、日期样式。时间轴拖动吸附到 15 分钟，键盘和时间输入可精确到分钟，同一时刻起止计为 24 小时。排除日期复用 `GlassDatePicker`。各值班职能共用当前草稿，选择一行只切换编辑对象。跨页保留草稿，切换周期走离开确认并重建对应周期的方案视图。生成前不统计缺口，生成后从每格的 `gap` 计算缺人次和涉及格数，定位操作只改变视图，不提交业务修改。人选来自当前班表版本，生成值班表不以人员班表确认为前提。
- 值班表信息层级：日期值班矩阵仍是默认主工作面；方案选择、生成、确认和导出位于紧凑命令区，规则编辑只在原位置按需展开。每个值班职能只组织名称、时段、表中身份、每日人数、连续天数、姓名分隔符和正式岗位范围；生成后使用服务端 `employee_stats` 展示“每人值班次数/小时”（按次数从少到多）与缺口摘要，不在前端自行计算均衡结论。不复制无下一步的统计或说明。方案已确认后，「确认值班表」显示为禁用的「已确认」，主按钮切为「导出 Excel」；重新生成后可再次确认。若已确认方案对应的人员班表已经变化，状态改为“已确认 · 需重新确认”，确认按钮显示“需重新确认”，主按钮切为“重新生成值班表”，避免继续展示“已确认”而忽略过期。该布局不改变值班方案的保存、预览、锁定、确认、过期保护、单格编辑或候选资格，也不把值班身份解释为人员 Backup。
- 是/否、启用/停用等普通布尔值使用共享 `BooleanSwitch`；选择集合和危险操作的确认继续使用各自现有控件，不能为了统一外观而改变确认语义。
- 可编辑数字使用共享 `NumericInput`，统一隐藏浏览器原生微调按钮并用 Phosphor 上下箭头提供增减操作（值班人数与连续天数使用同一控件的左右加减按钮与单位）；原有最小值、最大值、步长、方向键、禁用和只读语义保持不变。个人 CPD 的固定值只显示一个可编辑数字；百分比模式使用 10%～200% 的连续滑块，并同时展示岗位默认值与当前有效 CPD。多选恢复默认由一个权威手势状态机处理：单击只在松开时切换一次，拖过多行沿起始行意图对每行幂等选择或取消，反向或重复经过不二次改写，指针取消则恢复本次手势前状态，键盘仍采用复选框实际 `checked` 值。选择和恢复默认只改变页面待保存草稿；只有保存成功后，服务端 `productivity` 状态才成为个人 CPD、预测应配人数和下一次排班的唯一输入，renderer 不保留并行事实。离开保留页时先完成原退场，再清除临时多选模式；快速返回会取消清理。
- 所有页面的单选下拉必须复用 `GlassSelect`，多选下拉必须复用 `GlassMultiSelect`；不得新增原生 `<select>` 或页面专属下拉实现。两个组件统一通过 portal 渲染带真实模糊的菜单层，并保留相同的展开/收起动效、外部点击关闭、Esc、方向键、Home/End、Enter/Space、可见焦点与触发按钮焦点恢复。菜单由共用 `useFloatingMenu` 按选项内容自然定宽，最低不窄于触发框，最长不超过窗口可用宽度；触发框或菜单尺寸变化时重新定位，靠近窗口边缘时向内避让。页面只能用 `className` 调整宽度、密度或布局，不得覆盖这套菜单材质和动效；非选择型的详情披露与专用操作弹层继续按其自身语义实现。
- 导航、顶部周期区、页面标题、按钮及其他操作型控件属于界面外壳，必须设置 `user-select: none`；输入框、可编辑内容和业务表格文本保持可选择，不能用全局禁选破坏复制或编辑。
- 主导航切换先在连续两个动画帧中完成选中态与旧页退场，再激活新页的首挂载和首轮数据读取；这是给首次进入重页面让出合成绘制帧的节奏控制，不得缩短、取消或替换既有的导航、标题和正文进入/离开动效，也不得改变草稿、滚动位置、焦点恢复或 active-gating 语义。
- 页面正文在主切换时按直接内容块做短间隔的透明度与位移渐进进入，所有块仍使用原有的退出动效；设置页类别切换还要按前进/返回方向完成成对的内容进出与内部轻量渐进。此类动效只允许使用 `opacity` 与 `transform`，不得阻断输入、键盘操作或高频矩阵交互。
- 设置页呈现：显示偏好、排班规则与排班生成共用一条 `1180px` 居中内容列，不按窗口宽度拉伸表单；显示偏好按日期格式、界面主题、人员显示、窗口尺寸四块等宽卡片组织，窗口尺寸直接写实际分辨率。排班规则页先用三张等宽模板卡表达模板名称、作用、适合场景和“当前草稿/当前已保存”状态，再用固定优先顺序层表达“先保护 / 如何取舍 / 冲突时”和该层规则名称；展开一层后才出现规则开关、同层影响力和数值，规则卡左侧只放名称与说明、右侧只放控件。层、规则、启停能力和影响力选项仍只用服务端返回值，renderer 不补造或按数值重排；模板与规则的改动只形成本地草稿。「排班生成」页签以电脑资源（推荐 / 优先完成）和人员安排（尽量少用人 / 推荐配置 / 更多保障）两组卡片复用显示偏好的控件与布局，保存只写本机生成偏好，不调用服务端写接口；未保存草稿与显示/规则共同纳入设置页 dirty 和离开确认。节假日与调休、岗位与 CPD 属于排班输入，设置页只说明它们位于“基础配置”，不复制第二套编辑入口。
- 共享操作控件（`.button` 及面板内联/图标按钮）的悬停抬升与按下压缩只用独立的 `translate`、`scale` 属性并复用 `--motion-lift`、`--motion-press`、`--press-scale`，不得改写成 `transform`：Motion 驱动按钮的 `transform` 通道必须保持独占，否则动画会被 CSS 过渡二次插值。
- 卡片层级由 `--shadow-raised`（接触阴影＋环境阴影＋柔和外扩）与 `--surface-highlight` 顶部内高光组成，浅色与深色主题各自覆盖；普通表格行的悬停反馈沿用 `--color-table-hover`，`.table-shell.matrix` 继续由自己的行列十字准星负责，不得再叠加整行底色。非矩阵数据表只保留横向分隔线（竖线改为透明但宽度不变，避免列宽跳动），密集矩阵继续保留完整网格。
- 表格吸顶：宽度不超过可用区的表格会去掉横向滚动容器（`.table-shell-flat`，同时 `overflow-x/y: visible`），使 `th` 的 `sticky` 相对页面滚动容器生效，并在表头被内容压住时（`.header-stuck`）出现 `--shadow-sticky-header`。表头背景在吸顶状态下必须不透明，否则下方行会透出来。表格一旦需要横向滚动（宽度超出可用区），自动回退为滚动容器，表头随页面滚走——浏览器无法同时对同一元素做横向滚动与页面级吸顶，主班表等二维矩阵继续用自身的内部滚动与吸顶。加载态改用静态骨架条（`.grid-skeleton-row`）保持表格形状，不做循环闪烁，加载文案保留在 `.sr-only` 行里供读屏。
- 滚动与聚焦反馈：`.page` 滚动超过 6px 时给 `.content-shell` 加 `is-page-scrolled`，顶栏因此出现一条细阴影，表示内容正从工具栏下方滑过；输入类控件获得键盘焦点时用 3px 半透明光晕（`--color-selection`）加主色描边，按钮与勾选类控件保留 2px 实描边。
- 明暗主题切换共用 `520ms` 与 `cubic-bezier(0.65, 0, 0.35, 1)`；快速反向必须复用当前动画进度并反转，不能重新从端点开始、闪白或跳变。浏览器不支持 View Transition 时，fallback 使用同一时长和 easing 覆盖颜色、背景、边框、阴影与图标颜色并按统一缓冲清理。`prefers-reduced-motion` 继续使用相同产品动效；除主题切换外，不借此改变页面、弹层、披露、反馈或布局动效的触发、方向、时长和退场。
- `EditableGrid` 只有在调用方明确请求行布局动效时才渲染 Motion 行；其余普通表格与矩阵必须使用原生行节点。全局悬浮滚动条在对应滚动容器脱离 DOM 后必须回收轨道。班表和候选后台任务只在窗口处于前台时轮询；前台保持每秒刷新、每类任务同一时刻只允许一个在途请求，终态后立即停止。
- 滚动责任与稳定几何：一个方向只能有一个权威滚动容器。页面 `.page` 负责纵向滚动，并以 `scrollWidth <= clientWidth + 1` 作为不得产生横向滚动的强约束；保留 `overflow-x: auto` 是为了让回归可被原生验收发现，不能改成 `hidden` 或 `clip` 掩盖错误。普通宽表只声明 `overflow-x: auto`，菜单、抽屉和有最大高度的列表只声明 `overflow-y: auto`，仅主班表等明确的二维密集矩阵可同时声明横纵滚动。renderer 样式禁止使用未区分方向的 `overflow: auto`。页头常驻命令区必须位于标题右侧并保持单行；内容区工具区根据自身可用宽度排布，不能只按整个窗口宽度设置断点；展开详情必须参与主区排版，在窄宽度下原位下置，不得绝对定位覆盖矩阵或后续内容。
- 悬浮滚动条只为计算样式明确允许 `auto`/`scroll` 且实际超出容器的轴创建轨道；轨道挂在所在应用外壳的层级内，低于菜单、弹层和详情。鼠标或笔悬停实际横向溢出的区域或其滚动条时，只显现对应横向轨道，悬停期间保持可拖动；离开后沿用原空闲延迟及渐隐，原滚动与键盘焦点触发、渐显渐隐时长不变，不因悬停无溢出区域而显示轨道。目标或直接内容尺寸变化、内容替换、祖先滚动、窗口尺寸变化与重新回到前台时必须从当前几何重新定位；某一轴不再溢出或目标离开 DOM 时立即销毁对应轨道和观察器，不能保留孤立轨道。新增或调整滚动面后运行 `npm.cmd run check:renderer-layout`，并在原生 Electron 覆盖 1920×1080、1440×900 的无页面横向滚动、控件不相交、预期轴滚动和无残留轨道；1440×900 是当前最小支持桌面规格。
- 班表主矩阵、班表页个人需求矩阵和周期与需求页个人需求矩阵的行列方向是互不影响的本机 `localStorage` 偏好，分别使用 `scheduler:matrix-axis:schedule`、`scheduler:matrix-axis:schedule-requests` 与 `scheduler:matrix-axis:cycle-demand-requests`。只接受 `date` 或 `employee`；读取失败、缺失或无效值时，主矩阵回退为 `date`，两个个人需求矩阵回退为 `employee`，不向 API 或数据库写入该偏好。
- `GlassDatePicker` 的当前日历视图与已提交日期分离：1000 至 9999 年的年份输入/步进、月份选择和“回到今天”只改变查看位置；只有选中具体日期或清空才调用 `onChange`。保留现有日历键盘导航、Esc 关闭和触发按钮焦点恢复。

- 人员名册、岗位配置、班次与岗位班次人力继续使用 `EditableGrid`；限定的密度与对齐样式由调用方 `people-data-table` 归属，不扩展到主班表。导入预检只在共用 `ImportPreflightDialog` 的六类问题明细使用 `ImportIssueTable` 和精确锁定的 `antd@6.6.8`：保留每个返回实例及原始行号，缺失字段显示“未提供”，分类、排序和每页 20 条只改变查看方式，不改变报告计数或导入许可。弹窗负责纵滚、表格负责横滚；报告首次展开按内容确定高度，分类切换保持该高度，原确认与取消链路不变。
- 导入预检组件和依赖资源由 Vite 构建为本地文件，运行包沿既有 `app-dist/` 复制路径提供；`vite.config.ts` 汇总实际打入产物的依赖许可证为 `THIRD_PARTY_NOTICES.txt`，缺少许可证会使构建失败，单独保留的许可证位于 `public/licenses/`。员工运行不需要 CDN、账号、云服务或额外 Node/Python 环境。

## 大改注意事项

- 保持 `ScheduleInput`、`SolveResult`、`Assignment`、`Conflict` 的语义稳定；确需改字段时同步 API、前端类型、导出和脚本。
- 算法内部可以重构，但 DB 读写仍应停留在 `ScheduleService`/`ScheduleRepository`，不要把 I/O 混入 `solver/`。
- 新增规则时要同步 `rules.py`、`schema.sql` 默认值、`database.py` 迁移、求解约束、排后校验、冲突 `metadata.rule` 和验收脚本。
- 调整岗位匹配、班次时间、请求类型时，要检查 `import_service.py`、`schedule_service.py`、`solver/scheduler.py` 中是否存在重复的匹配/解析逻辑。
- 人工调整与锁定是高优先级业务语义：自动排班不能覆盖锁定记录，手工改班后必须重新校验并更新冲突和欠休。
- 局部重排 preview/apply 必须共用同一 preview 结果口径；若未来加入并发编辑保护，应在 apply 前校验 preview 版本或当前单元格旧值。
- `objective_mode` 是局部重排临时目标，`rule_template` 是全局规则配置；不要把二者混成同一个持久化字段。
- `fairness_ledger` 与 `rest_debt` 的欠休口径必须同源：刷新账本前先重建本周期 `rest_debt` 并核对 `rest_debt_detail`。逐日还休应在实际还休发生的周期抵扣公平累计；历史缺少日期的聚合还休保留原周期口径，不能在前端或账本层另算休息目标。
- 结果要尽量确定性；当前 CP-SAT 使用 `min(8, CPU 核数)` 个工作线程和固定随机种子，同一输入可能得到不同但等价的班表，候选批次仍要求证明最优，自动排班在强规则与人数全部满足且已运行至少 15 秒后提前停止（个人需求未满足时最多等到 90 秒）。如再改并行或随机策略，需要说明稳定性影响并更新验收。
- 若重构目标函数，应先保持 P1-P10 的版本、回滚、导出和公平账本快照契约不变；新增公平目标时同步评分卡、版本对比和验收脚本。

## 验收

Windows 成品交付与启动专项（运行包目标为 Win10/11 x64；不将构建机证据等同目标电脑验收）：

```powershell
# 在 Windows x64 的 Python 3.11/3.12 开发虚拟环境准备构建依赖
.\.venv\Scripts\python -m pip install -r requirements-build.txt
npm.cmd ci
node scripts/runtime-launch-check.cjs
.\.venv\Scripts\python -m unittest tests.test_runtime_paths tests.test_schedule_jobs tests.test_schedule_candidate_batches tests.test_staffing_comparisons
.\.venv\Scripts\python scripts/package_local_scheduler.py --project-root . --audit-only
.\.venv\Scripts\python scripts/package_local_scheduler.py --project-root . --keep-unpacked
# 对已解压成品重跑；传入含 EXE 的文件夹
.\.venv\Scripts\python scripts/runtime_package_check.py "<解压目录>" --report tmp/runtime-package-check.json
```

仓库 `scripts/package_local_scheduler.py` 复用原独立打包流程：重建 renderer、PyInstaller onedir 冻结后台、完整复制 Electron/资源，生成带输入和运行文件 SHA256 的 `runtime-manifest.json`，附独立的运行环境检查 EXE（使用 Win10/11 自带 .NET Framework，无需 Python/Node 或 PowerShell 脚本执行权限）。覆盖检查拒绝未知顶层目录，新增运行资源必须明确纳入。归档禁止业务库、源码、开发依赖、测试、样例、缓存及日志；不使用 UPX、不盲删 DLL。仅构建环境使用 `requirements-build.txt`，不会把开发虚拟环境塞入 ZIP。输出为 `build/LocalScheduler-windows-x64-*.zip` 及验收 JSON；存在同名输出时拒绝覆盖。

打包验收使用新建临时库、仅保留系统目录的 PATH，调用冻结 EXE 验证全部自有模块导入、token 保护、真实 Excel 导入/导出、自动排班 worker、四候选 worker、人力比较 worker及重启数据保留。独立检测器验证运行文件完整性、目录写权限及隔离后台健康，不打开真实库。原生验收须进一步在含中文/空格/括号的路径打开 EXE、关闭重开、移动目录重开；干净 Win10/11 无开发环境、离线启动需在相应目标机器另行验收。机器报告只留 `tmp/` 或 `build/`。

### 许可材料与 GitHub 发布

公开源码前，核对目标分支的 [LICENSE](../LICENSE)、[第三方清单](../THIRD_PARTY_NOTICES.md)、素材权属和样例数据。若公开已有仓库，还要检查其他分支、提交历史、工作流记录和旧下载附件。新清单仅覆盖对应版本。

Windows 构建使用仓库内的 `scripts/package_local_scheduler.py`。Vite 汇总实际进入界面的包，并补入经 PostCSS 生成样式的 Tailwind 和可能被消去入口的 Motion。`scripts/runtime_notices.py` 用冻结后台的同一虚拟环境读取 Python 的许可原文，按 `pyproject.toml` 的依赖和当前平台逐层解析，另收录打包辅助库。缺原文、缺对应版本的 Electron 或 OR-Tools 补充文件、ZIP 缺少必要许可文件或文件为空时，构建报错。项目声明使用 `PROJECT-LICENSE.txt`，根目录 `LICENSE` 留给 Electron。

升级依赖时同步核对 `requirements.txt` 与 `pyproject.toml`，在安装构建依赖的干净环境执行 `npm.cmd run build` 和 `.\.venv\Scripts\python.exe scripts/runtime_notices.py tmp/notice-review`。将 `app-dist/THIRD_PARTY_NOTICES.txt` 与 `tmp/notice-review/python.txt` 分别对照并更新 `docs/licenses/renderer.txt`、`docs/licenses/python.txt` 和第三方清单。Electron 或 OR-Tools 换版时，先按上游实际版本核对依赖、补丁、版权和源码入口，再提供新的版本文件。

发布 Windows 成品前，核实实际装入的库、构建选项和对应源码，尤其是 [FFmpeg](https://ffmpeg.org/legal.html)、[COIN-OR](https://www.eclipse.org/legal/epl-2.0/) 和 [Eigen](https://www.mozilla.org/en-US/MPL/2.0/)。按条款提供对应版本的源码、补丁、构建说明及获取方式。许可文件检查不能验证二进制与源码是否匹配。

运行仓库 Windows 构建工作流获取成品 ZIP、验收 JSON 与 SHA256，再由维护者将成品 ZIP、校验文件和必要的源码材料添加到 GitHub Release。发布运行包后，README 应链接到已发布的附件。GitHub 自动生成的源码压缩包不包含 Windows 运行环境。未经目标电脑验证，不宣称全 Windows/所有企业策略兼容。

提交到 `develop`/`main` 或发起 PR 时，`.github/workflows/checks.yml` 按同一口径运行渲染器构建、样式/布局与导航契约、单测子集、sidecar 与 API 冒烟、规则约束和代码健康；CI 证据只用于守门，不替代原生桌面验收。

常用检查：

```powershell
.\.venv\Scripts\python scripts\make_sample_data.py
.\.venv\Scripts\python scripts\init_db.py
.\.venv\Scripts\python scripts\e2e_real_schedule_check.py
.\.venv\Scripts\python scripts\schedule_scale_acceptance.py --work-dir tmp\schedule_scale_acceptance
.\.venv\Scripts\python scripts\import_mvp_check.py
.\.venv\Scripts\python scripts\rule_constraints_check.py
.\.venv\Scripts\python scripts\rule_setting_differences_check.py --report tmp\rule_setting_differences\rule_setting_differences_report.json
.\.venv\Scripts\python scripts\scheduling_audit_acceptance.py --work-dir tmp\scheduling_audit_acceptance
.\.venv\Scripts\python scripts\scheduling_mvp_check.py
.\.venv\Scripts\python scripts\forecast_capacity_check.py
.\.venv\Scripts\python scripts\preflight_health_check.py
.\.venv\Scripts\python scripts\import_preflight_check.py
.\.venv\Scripts\python scripts\candidate_recommendation_check.py
.\.venv\Scripts\python scripts\adjust_preview_check.py
.\.venv\Scripts\python scripts\local_reschedule_check.py
.\.venv\Scripts\python -m unittest tests.test_schedule_adjustment_requests
.\.venv\Scripts\python scripts\manual_export_mvp_check.py
.\.venv\Scripts\python scripts\existing_excel_template_check.py
.\.venv\Scripts\python scripts\version_management_check.py
.\.venv\Scripts\python scripts\cross_cycle_release_check.py --work-dir tmp\cross_cycle_release_check
.\.venv\Scripts\python scripts\api_smoke_test.py
.\.venv\Scripts\python -m unittest tests.test_schedule_view_summary
.\.venv\Scripts\python scripts\acceptance_audit.py
.\.venv\Scripts\python -m unittest tests.test_rule_templates tests.test_schedule_score_service tests.test_conflict_root_cause tests.test_fairness_ledger tests.test_schedule_versions
.\.venv\Scripts\python -m unittest tests.test_schedule_jobs
.\.venv\Scripts\python -m unittest tests.test_schedule_candidate_batches
.\.venv\Scripts\python -m unittest tests.test_settings_backups
.\.venv\Scripts\python -m unittest tests.test_scheduler_preprocessing
.\.venv\Scripts\python -m unittest tests.test_standard_request_template
.\.venv\Scripts\python -m unittest tests.test_attendance_exceptions
.\.venv\Scripts\python -m unittest tests.test_solve_result_termination tests.test_staffing_policy
.\.venv\Scripts\python scripts\code_health_report.py --report tmp\code_health\code_health_report.json
npm.cmd run build
npm.cmd run check:sidecar
npm.cmd run check:renderer-layout
node scripts/workspace-interaction-check.mjs
npm.cmd run check:settings-backup
npm.cmd run check:navigation-performance
```

性能与代码健康验收分为三级，按实际改动升级，不能用高级别报告替代低级别的快速守门，也不能把构建、浏览器或静态检查写成原生桌面证据：

- 日常门禁：触及主导航、页面保留、请求生命周期、重数据提交或页面动效时运行 `npm.cmd run check:navigation-performance`；触及布局、滚动面或样式时补 `npm.cmd run check:renderer-layout`；触及自有代码职责或依赖时运行 `.\.venv\Scripts\python scripts\code_health_report.py --changed-path <path> --report <tmp-report>`。这些检查必须保持无生产采样器、常驻监听器或轮询开销。
- 阶段门禁：renderer 变更运行 `npm.cmd run build`，跨 preload/API 接缝补 `npm.cmd run check:sidecar`、`.\.venv\Scripts\python scripts\api_smoke_test.py` 和对应领域专项；导航、数据生命周期或密集表格发生变化时，再对受影响路由运行原生 trace。临时 trace、截图、数据库和机器耗时报告只放在 `tmp\`，不得提交为产品契约。
- 最终门禁：使用生产构建与 `npm.cmd start`，并先把 `LOCAL_SCHEDULER_DB` 指向 `tmp\` 下新建或复制的隔离数据库；不得读取或写入默认业务库。在 1920x1080、1440x900 两档原生窗口中逐动作覆盖全部主页面的冷启动、首次进入、返回、快速往返、滚动、临时层、空/加载/错误/禁用/成功/陈旧状态，每条受影响路由至少采样 5 次。点击到可见反馈 P95 必须小于 100ms，帧间隔 P95 必须小于 20ms；同时记录并解释单次峰值、长任务、React 提交、请求扇出、空闲 CPU，以及连续至少 20 轮切换后的堆、DOM、监听器、观察器、计时器和轮询变化。构建、浏览器、sidecar、CDP、可访问性树、截图和慢放只能辅助定位；最终结论必须来自唯一目标 Electron 窗口的真实输入，无法原生操作的路径必须单独列出。

生产式原生验收可从以下隔离空库启动；需要业务数据时只向该路径导入或复制匹配场景，关闭进程后清除当前终端中的环境变量：

```powershell
$acceptanceRoot = Join-Path $PWD "tmp\native-acceptance"
New-Item -ItemType Directory -Force $acceptanceRoot | Out-Null
$env:LOCAL_SCHEDULER_DB = Join-Path $acceptanceRoot "scheduler.db"
.\.venv\Scripts\python scripts\init_db.py
npm.cmd run build
npm.cmd start
```

`scripts\code_health_report.py` 输出机器可读 JSON，包含全部自有代码文件的职责体量、模块级依赖环、精确重复块、疑似未用显式导出和例外理由。没有理由的超阈值职责文件或依赖环会返回失败；重复块和疑似未用导出只提示复核，不能单独作为删除依据。删除仍须同时具备静态零引用、动态入口排除、匹配自动化以及专项或原生行为证据。增量示例：`.\.venv\Scripts\python scripts\code_health_report.py --changed-path renderer\pages\SchedulePage.tsx --report tmp\code_health\schedule_page.json`。

`scripts\e2e_real_schedule_check.py` 使用 `sample_data\e2e_realistic\` 的 14 天真实链路样例，覆盖导入、健康检查、自动排班、评分卡、冲突根因、人工调班、局部重排和最终导出；其余脚本保留为算法、导入、导出、版本等专项回归。

`scripts\rule_setting_differences_check.py` 是排班设置逐项差异证据入口；覆盖矩阵见 `docs\RULE_SETTING_EVIDENCE_MATRIX.md`。它只使用内存最小见证或新建临时 SQLite 数据库，在同一确定性条件下只改变一个变量，并把“基线、唯一改动、预期差异、实际差异、结论”写入 JSON。默认报告路径为 `tmp\rule_setting_differences\rule_setting_differences_report.json`，不得读取默认业务库，也不得只以接口成功或评分变化作为结论。

`scripts\scheduling_audit_acceptance.py` 是大审计的长期总入口：按顺序运行规则逐项差异、14 天真实链路、规模与失败保护、桌面手动测试包四组证据，所有 SQLite 和报告都写入 `--work-dir`，不读取默认业务库。手动测试需要单独准备测试包，仓库未附带该包。可用 `--manual-package` 指定目录。该包包含一套通用基础数据和十组场景差量；场景 02 的确定性边界固定为首周 14 个班、恰好 2 条 H02 连续工作强冲突，并明确标记为待人工处理草案。手动包检查先复制桌面正式包到临时目录，再执行预检、确认导入、真实 CP-SAT、冲突、版本、工作簿结构和哈希清单，不改写桌面原件。
E2E options: report path tmp\e2e_real_schedule\e2e_report.json; use --refresh-fixtures to regenerate fixtures, --max-time-seconds 60 to tune solve time, and --work-dir to choose the temp DB/report directory.

`scripts\cross_cycle_release_check.py` 只在 `--work-dir` 指定的临时目录创建 SQLite 数据库，串联上期正式发布、本期自动/人工/局部重排/候选、发布、发送、确认、发布后改动、撤回、重发和调班 preview/apply；重发时验证变化员工需要再次确认、未变化员工保留原确认事实。报告保存关键表前后快照与摘要，并验证过期或失败分支不改写当前班表、发布、交付、评分、欠休、公平账本或版本。

scripts\schedule_scale_acceptance.py 是本轮后台扩容与候选比较的组合验收入口。它只在 --work-dir 的新建临时子目录中创建 SQLite 数据库，绝不读取或写入默认业务库；JSON 报告默认写到 tmp\schedule_scale_acceptance\scale_acceptance_report.json。脚本经现有 HTTP 链路验证 50/300/1000 人、14 天的临时库求解，记录诊断和调用耗时；同步探针的预算只用于验收，不改变无时限后台质量锁定语义。若探针结果为 status = "incomplete"，脚本必须核对旧班表、冲突、评分、欠休、公平账本和版本都未变化；报告中的 search_incomplete 仅在 termination_reason = "time_limit_without_solution" 时使用，是验收标签而非新的产品状态，其余未完成记录为 incomplete_without_solution。

该入口还会启动真实后台 worker 后读取现有班表矩阵，记录响应，再要求 cancel 在 5 秒内落到 cancelled，并核对旧状态未被覆盖。超时、worker 失败、历史 expired 和基础版本 stale 的防覆盖分支使用受控的临时 worker 结果，不新增生产故障注入能力。日期规则检查覆盖节假日人数倾向、调休工作日和周休边界；四方案检查由真实候选 worker 顺序生成 coverage -> cost -> fairness -> preference 四份只读快照（其中 `cost` 是兼容 ID，界面名称为“精简用工”），随后仅应用其中一份，并验证只新增一个 candidate_plan_apply 正式版本。

后台自动排班、候选批次和临时人力比较的 runner 进度/结果文件使用唯一临时文件原子替换；Windows 轮询读取造成的短暂 `PermissionError` 只做有限重试，超过上限仍按既有失败状态收口，不静默吞错或改写当前班表。

算法/规则只改 Python 时，优先跑 `rule_constraints_check.py`、`scheduling_mvp_check.py`、`forecast_capacity_check.py` 和 `tests.test_scheduler_preprocessing`。触及候选预过滤或安全组件时，还要运行 `scripts/ortools_version_benchmark.py --runs 3 --report <report.json>`，确认 1000 人稀疏样例候选减少率不低于 60%，并保留分组/回退统计。升级 OR-Tools 前，必须分别在当前和候选隔离环境运行该脚本的 `--runs 3 --report`，再以 `--baseline-report`、`--candidate-report`、`--comparison-report` 比较；比较不接受则不得更新依赖 pin，报告仅留在 `tmp/` 不提交。触及版本、回滚、正式发布、员工交付或指定版本导出时补 `version_management_check.py`；该入口覆盖 `tests.test_schedule_versions` 与 `tests.test_schedule_publications`。触及 API 或桌面调用链时再补 `api_smoke_test.py`、`npm.cmd run build`、`npm.cmd run check:sidecar`。

触及后台自动排班时，补 `tests.test_schedule_jobs`：覆盖三档资源映射、无用户时限的完整求解、runner 只求解不写库、状态流转、全局互斥、取消、历史过期保护、重启中断、基础版本保护、成功版本化写入和 API start/status/cancel 链路。

触及候选批次时，补 `tests.test_schedule_candidate_batches`：覆盖四方案顺序生成、部分未完成仍保留成功快照、候选不污染当前班表和版本、后端指标/员工变化、基础版本过期拒绝、锁定保留，以及通过 API 应用后只创建一个正式版本并刷新评分卡和公平账本。

触及首页正式执行观察、班表版本检查或两页跨页定位时，补 `tests.test_schedule_view_summary`、`api_smoke_test.py`、`npm.cmd run build`、`npm.cmd run check:sidecar` 与 `npm.cmd run check:renderer-layout`。原生 Electron 使用临时数据库，在 1920×1080、1440×900 覆盖：首页/班表首挂载、空/加载/结果/错误与就近重试、周期和周快速往返、岗位及员工筛选、执行/工作/历史版本、迟到响应、首页定位到班表、切到当前工作版本、返回原锚点、主导航完整离场、响应式抽屉关闭与快速反向、重启恢复；同时确认页面无横向溢出、控件相交、残留滚动轨道、闪白或先隐藏后退场。

触及节假日、调休工作日、需求缓冲或人力策略时，补 `tests.test_staffing_policy`：覆盖旧库迁移、日期类型与人数倾向校验、法定节假日 OFF 不替代周休、调休工作日按普通工作日、三档节假日人数目标、无金额的工时指标，以及评分卡和版本快照不漂移；并继续按触及范围运行评分、版本、API 和前端检查。

触及人力方案临时比较时，补 `tests.test_staffing_comparisons`、`forecast_capacity_check.py`、`api_smoke_test.py`、`npm.cmd run build`、`npm.cmd run check:sidecar` 与 `npm.cmd run check:renderer-layout`。原生 Electron 使用临时数据库，在最小支持规格 1440×900 至少覆盖最长选项、两个方案、快速改动、运行/取消/错误/过期、键盘与焦点、进入/退出和快速反向、运行中切页、纵横滚动边缘及返回原位置；同时核对正式业务表前后快照完全一致。
