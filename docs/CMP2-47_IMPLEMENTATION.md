# CMP2-47 — Add Metric estimates to To-do Tasks

## 安装与运行

本包是基于上传代码的完整项目副本。不要覆盖自己原有的 .env；本包不包含密码、.git、虚拟环境及缓存。

1. 解压后用 VS Code 打开 COMP639_Project_2_momentum 文件夹。
2. 使用原项目的虚拟环境，或运行 `python -m pip install -r requirements.txt`。
3. 将自己的 .env 放在项目根目录；新环境参考 .env.example。
4. 在已有数据库确认已执行 003_premium_feature.sql、004_gamification.sql、005_todo_list.sql，再执行 sql/006_metrics.sql。006 可重复执行。本功能没有另建重复表。
5. 新数据库先执行 database_schema.sql，再按 001 至 006 顺序应用迁移。不要对已有数据库运行会清空数据的 database_seed.sql。
6. `flask --app momentum run --debug`。

## 使用流程

- 用有效 Trial/Premium 用户打开项目的 Create task 或 Edit & assign。
- 点击“Manage my Metrics and historical values”进入 /metrics。
- 创建自己的指标，例如 Translation，单位 words。
- 输入属于自己的已完成 Time Entry ID，为对应时间段录入实际产出；同一指标在一条记录中只能录入一次。
- 新建/编辑任务时选择 Set or replace with my Metric，选择指标、输入正数目标，并选择最近 10 条或全部历史。选择 Keep 时保持已有目标，Clear 时移除目标。
- 任务列表和 Task work 页面显示指标、目标、估算依据用户、样本数及预计耗时。无历史时任务仍能保存，并显示历史不足。
- 完成任务时可选择自己的指标、填写本次会话的实际产出。不填写则仅完成原有计时流程。
- 如果已有多个会话，请只填写最后这一段会话的产出；不能把整个任务总产出配给最后一小段耗时。先前已暂停的记录可通过 /metrics 的历史实际值入口填写。

## AC 对应

| AC | 实现 |
|---|---|
| 1 可选个人活动指标及正数目标 | 复用 todo_task_metric_targets，后端校验所属用户、归档状态、正数和精度；无目标的旧任务保持有效 |
| 2 显示指标、目标、估算及依据用户 | 两个任务展示页面共用 _metric_display.html |
| 3 与独立估算器相同规则 | /metrics 独立估算器及任务共用 momentum.metrics.estimate；默认最近10条，可使用全部历史；最佳=目标/最快率，平均=目标/生产率算术平均，最差=目标/最慢率 |
| 4 历史不足提示 | 零样本明确提示；单样本明确标记，不冒充多样本估计 |
| 5 不混合不同用户历史 | 查询同时限定 Metric owner、Time Entry owner；保存 estimate_user_id；其他成员查看任务不会改变估算依据 |
| 6 计划不自动变成实际 | 计划表和实际表分离；目标保存不写 time_entry_metric_values |
| 7 完成可填实际值并关联生成记录 | Complete 调用 save_actual，使用当前工作用户自己的指标；与完成、会话关闭、Time Entry 保存同一事务，失败全部回滚 |
| 8 保留权限及订阅规则 | 原任务角色/创建者锁定/归档/重叠规则保留；新 Metric 写操作重新查询当前用户订阅；已过期用户不生成新估算 |

## 开发边界

增加了 CMP2-47 独立运行所需的个人指标创建、历史实际值录入及独立估算入口，并未声称完成 CMP2-43/44/45/48 的完整管理功能。后续其他分支应复用三张现有表和共用估算服务，避免创建重复结构。

原包 __init__.py 导入 tracking_goals 和 achievement_catalogue，但缺少两个文件。本包仅在这些模块实际存在时注册；恢复文件后自动注册，不创建虚假的空实现。这两个原有功能在缺文件情况下依然不可用。

现有 006 的数据库触发器只检查部分数据规则，任务权限和当前操作者检查必须继续由服务端执行，不能只依赖隐藏按钮。

## 自动化验证

```powershell
python -m unittest tests.test_cmp2_47_metric_tasks tests.test_cmp2_25_create_project_task tests.test_cmp2_26_view_project_tasks tests.test_cmp2_27_task_work_session tests.test_cmp2_28_pause_resume tests.test_cmp2_29_task_role_permissions tests.test_cmp2_30_task_assignment tests.test_cmp2_32_task_expiry tests.test_cmp2_31_standard_csv -v
```

70项相关测试通过。其中15项新增 CMP2-47 测试，55项原任务/CSV回归测试。原任务模板测试新增了指标上下文的空数据桩，保证这些隔离测试不连接真实数据库；新增测试单独覆盖指标查询和写入逻辑。

应用启动、/health、所有 Jinja 模板语法检查通过。数据库读写测试使用 Mock，未完成真实 PostgreSQL 或浏览器手动验收，也未进行 PythonAnywhere 部署。

全项目测试存在原有的成就目录、个人目标缺文件，以及 CMP2-38/39/40 JSON/打印功能相关失败，不能据此宣称整个项目全部通过。详见 TEST_RESULTS.txt。
