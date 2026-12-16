# 排班设置差异证据矩阵

本矩阵是 Prompt 1 去重清单在 Prompt 3 的可执行覆盖索引。权威机器报告由以下命令生成：

```powershell
.\.venv\Scripts\python scripts\rule_setting_differences_check.py --report tmp\rule_setting_differences\rule_setting_differences_report.json
```

报告中的每项固定包含“基线、唯一改动、预期差异、实际差异、结论”。所有求解见证使用临时内存输入或临时 SQLite 数据库、CP-SAT 单 worker、每个最小见证最多 5 秒；不会读取默认业务库。`focused_regression` 项会在新建临时数据库上复跑既有服务/API 断言，不把“接口成功”当结论。

| 去重项 | 可执行证据 ID | 通过标准 |
|---|---|---|
| H01 流入量承接 | `H01-no-forecast`、`H01-forecast-capacity` | 无预测时开关无额外影响；有预测和 CPD 时改变分配及预测能力诊断。 |
| H02 连续工作上限 | `H02-toggle-and-boundary` | 启停和 `max_days` 边界改变连续工作诊断；与 S02 分开。 |
| H03 班次间隔 | `H03-toggle-and-hours`、`unused-shift-rest-field-retired` | 合法 `min_hours` 跨越实际间隔时诊断改变；班次导入不再暴露无效 `min_rest_hours`。 |
| H04 休息目标与欠休 | `H04-tail-proportion` | 启停、`rest_days` 和不足 7 天尾段使用同一按比例口径；求解与欠休事实一致。 |
| H05 请假/不可排/入离职保护 | `H05-always-on-leave`、`employee-status-and-effective-dates` | 请假、非在职、未入职和已离职均从候选中排除；无关闭入口。 |
| H06 人手上下限 | `H06-minimum-maximum` | 最低人数改变分配；最低与最高竞争时保留最佳草案并给最高人数诊断；无关闭入口。 |
| H07 岗位资格保护 | `H07-primary-backup-boundary` | 无资格不安排；有效 Backup 可安排并明确标记；无无效参数和关闭入口。 |
| H08 每人每天一班 | `H08-one-shift-per-day` | 同日两个需求也不会给一人安排两班；剩余缺口可诊断；无关闭入口。 |
| H09、H10 | `retired-rules-forced-off` | 兼容数据即使写成启用，读取后仍强制关闭，所有模板也不得复活。 |
| S01 个人需求优先 | `S01-toggle-competition`、`soft-weight-low-medium-high` | 启停在偏好与公平竞争中改变分配；低中高影响力诊断系数严格递增；硬保护不受关闭影响。 |
| S02 避免连续工作 6 天 | `S02-vs-H02-boundary` | 启用后避免第 6 个连续工作日；没有 `target_days`；H02 仍单独定义硬上限。 |
| S03 不拆单休 | `S03-single-rest-shape` | 在隔离其他休息目标后，启用和提高影响力可改变工作—休息—工作形态。 |
| S04 不晚到早切换 | `S04-late-to-early` | 隔离 H03 后，启用 S04 会改变晚班后次日早班的人员选择。 |
| S05 备注长期班次偏好 | `S05-note-grammar-retired`、`retired-rules-forced-off` | 旧语法和普通备注产生相同分配；备注原文仍可读，但 S05 强制关闭且不重复计分。 |
| S06 连休保障 | `retired-rules-forced-off` | 强制关闭、无入口、无模板引用。 |
| S07 历史专项公平 | `retired-rules-forced-off` | 强制关闭、仅兼容读取、无入口。 |
| S08 周末公平 | `S08-weekend-history` | 启停和高影响力在个人需求竞争中改变周末分配，并输出规则诊断。 |
| S09 班次均匀 | `S09-shift-rotation` | 启停和高影响力根据历史班次次数改变分配；关闭后不保留规则目标。 |
| S10 Backup 公平 | `S10-backup-fairness` | 启停和高影响力根据历史 Backup 次数改变分配；关闭后没有残留最低惩罚，资格保护仍独立。 |
| S11 班次时段尽量连贯 | `S11-shift-continuity`、`template-real-assignment-differences` | 与 S09 隔离后，启用会改变早8/早9的短期分配；少于2个完整休息日尽量同一时段，休满2天后允许切换，明确班次需求可覆盖。 |
| 3 个规则模板 | `template-balanced`、`template-coverage_first`、`template-preference_first`、`template-real-assignment-differences` | 三模板配置唯一且重复应用不受污染；日常平衡、保障人手、员工需求在真实分配见证中都产生可观察差异。 |
| 模板与手工设置 | `template-custom-override`、`server-owned-rule-settings-contract` | 模板预览只改草稿且接口不写库；手工保存标记“自定义”；再次选模板不继承旧手工值，未保存草稿可撤销。 |
| 法定节假日、调休工作日与人数倾向 | `holiday-calendar-staffing-boundary` | 法定节假日可选尽量少排/按平时/适当多排；调休工作日按普通工作日；节假日 OFF 不替代 H04 每周休息目标。 |
| 岗位班次默认人手与周期覆盖 | `position-default-cycle-override` | 周期槽位覆盖替换同一默认槽位，不叠加；兼容参数边界可观察。 |
| 预测、生产率、CPD | `cpd-fixed-percent`、`forecast-value-and-cpd`、`H01-forecast-capacity` | 百分比 CPD 跟随岗位默认，固定 CPD 不跟随；CPD/预测值改变预测缺口诊断。 |
| 人员状态、日期、资格、Backup | `employee-status-and-effective-dates`、`H07-primary-backup-boundary`、`position-scope-runtime` | 候选边界按日期和资格生效；合理空白表现为覆盖缺口，不误报为随机漏排。 |
| 员工需求 | `employee-request-hard-vs-soft`、`S01-toggle-competition`、`request-import-preserve-withdraw` | 硬事实与 S01 普通偏好分别证明；空白保留、显式撤回和过期预览继续受保护。 |
| 锁定、手工班、既有非自动班 | `locked-assignment-precedence`、`candidate-stale-lock-and-single-apply` | 锁定优先于偏好和公平；预览/候选/应用不得静默覆盖，应用只创建一个版本。 |
| 运行岗位范围 | `position-scope-runtime`、`display-settings-no-server-fact-change` | 单/多岗位和范围内 Backup 改变真实候选；页面筛选只改变显示。 |
| 人手策略 | `staffing-strategy-buffer` | 成本控制/平衡/服务保障分别规划 0/一半向上取整/全部缓冲，并受 `maximum_staff` 限制。 |
| 四种候选与局部重排目标 | `candidate-and-local-objective-modes`、`candidate-stale-lock-and-single-apply` | 临时目标产生不同诊断权重，预览不写入；全局规则保持不变。 |
| 后台性能档 | `background-performance-profile` | 三档只映射 Windows 进程优先级；单 worker 和 300 秒上限不变。 |
| 兼容 API 开关 | `compatibility-api-entry-boundary`、`position-default-cycle-override` | `use_position_defaults` / `use_forecast_capacity` 保留 API 行为，但不伪装成设置页项目。 |
| 日期格式、人员显示、筛选 | `display-settings-no-server-fact-change` | 显示标签改变；班表、冲突、版本和运行快照逐行不变。 |
| 规则优先级、竞争与极端缺人 | `priority-rest-backup-extreme-shortage`、`H06-minimum-maximum`、`S02-vs-H02-boundary`、`S08-weekend-history`、`S11-shift-continuity`、`server-owned-rule-settings-contract` | 固定层间顺序由服务端返回且求解目标一致，不受同层影响力越级；休息或真实人手缺口可在资格保护内使用 Backup；极端缺人保留硬保护；S09 人员间均匀与 S11 同一人连贯只在最低层竞争。 |

## 操作风险回归

| 风险 | 可执行证据 ID | 通过标准 |
|---|---|---|
| 后台/候选旧结果覆盖新输入 | `background-stale-and-termination`、`candidate-stale-lock-and-single-apply` | 规则、基础版本或相关输入改变后结果过期，旧班表和版本不被覆盖。 |
| 300 秒与可行解处理 | `background-stale-and-termination` | 提前完成立即返回；到时 `feasible` 可采用；无可行解保留旧班表；最大时限为 300 秒。 |
| 版本规则事实与回滚 | `version-rules-and-history-export` | 版本冻结完整规则，回滚恢复目标版本规则。 |
| 历史整包混入当前需求模板 | `version-rules-and-history-export` | 历史整包不含当前周期需求模板。 |
| 评分成为产出门槛 | `background-stale-and-termination`、各规则行为见证 | 成功/保留由求解终态与过期保护决定；报告不以分数变化作为唯一证据。 |

报告保存在 `tmp/`，不提交运行产物；证据定义、测试和覆盖矩阵随代码维护。
