# v0.1.0-readonly-preview（本地交付修订）

发布日期：2026-11-12（2026-11-14 修订）<br>
状态：**已推送私有远端并打发布标签 `v0.1.0-readonly-preview`；许可证版权人为 `YueQiandesedianzi`。**

## 本次修订

- 按当前源码重绘项目架构，提供可维护的 SVG、PNG 与 `scripts/_gen_architecture.py`；当前实现与目标 Super-Agent 设计分开表达。
- 新增 `plugins/deepseek-workbench/`：在 DeepSeek Harness 中复用六案例事件与回放逻辑的**Host-only** 只读插件版；安装配置与实际验证限制见插件 README。
- 补齐插件 README，并把插件包收敛为与实物一致的 Host-only 形态：移除指向未交付 `client.js` 与 `tests/` 的导出/文件声明，以及 `dsh.client` 段。
- README 增加界面预览（桌面与移动端截图）与致谢小节，注明玻尔（Bohrium）token 支持；插图为合成数据案例，不含真实个人信息。
- 新增 `integrations/materials-modeling-skills/`：上游 v0.2 只读快照（MIT，含 `MANIFEST.json` 67 文件哈希）与 `integrations/README.md` 维护规则。
- 新增只读门禁视图：`frontend/mms.py` + `GET /api/project`、`GET /api/project/artifact`，前端“真实项目”入口呈现 R0–R11 门禁位置、allowed 开关、blockers、next_action、工件哈希与快照自带校验脚本输出；不写入项目、不提供“通过门禁”动作。
- 新增契约驱动原型：`workbench_contract.py` 让信贷与 CV/集成两个原型读取冻结 `model_execution_contract.json`、训练前强制 `check_group_leakage.py`、在 `run.completed` 记录 `contract_id`/`protocol_hash`；未传 `--contract` 时与既有基线逐项一致。
- 新增 `tests/test_mms_integration.py`（默认 19 项，真实契约运行由 `WORKBENCH_RUN_CONTRACTS=1` 启用）与 `scripts/make_credit_contract_fixture.py` 生成的冻结 fixture。
- README 改为图文版：新增契约模式对照图与 4 张 Mermaid 图，复用对象关系图、运行过程图与五张案例过程图。
- 新增 `scripts/_check_overlap.py`（渲染期文本碰撞审计）并修复对象关系图 10 处、契约图 4 处标签重叠；三张界面截图对应的页面经 DOM 审计确认零重叠。
- 新增 `scripts/_check_ui.mjs`：把原先分散在工作区外的浏览器冒烟脚本收进仓库，一次完成案例视图（桌面/移动）、门禁视图的功能断言、DOM 重叠审计与截图输出；同环境重复运行截图逐字节一致。
- CI 增加图表布局、文本碰撞（Windows）与界面自检（Linux）三步。
- 阶段 3.1 写回：`workbench_contract.py` 新增 `record-decision` 与 `rollback` 子命令，把人类决策追加进 `planning/decisions.jsonl`；默认 dry-run、需 `--apply`，带项目锁、写前备份、审计日志与幂等键；服务端与 UI 未开放写回（`POST` 仍 405）。
- 新增 `tests/test_writeback.py`（15 项）并修复备份目录同秒互相覆盖的缺陷；默认测试总数 33 → 48。
- v0.2 核心（M1）：新增 `workbench/` 包与 `python -m workbench` CLI —— 项目存储、CSV 数据检查与列角色、IID/分组冻结切分、内容寻址合同与人工批准、指标注册表（含方向与评分版本）、折内预处理的基线与随机森林/梯度提升执行器、运行产物清单与有效候选榜单、独立复算、可加载模型包与新进程预测、数字可追溯的 HTML 报告；新增 22 项测试，默认测试总数 48 → 70。
- 重写根 README，补齐两种使用方式、192 条事件 / 17 轮案例索引、测试命令、架构、安全与复现边界。
- 新增发布完整性回归：已登记快照缺失时，案例 API 返回结构化 `503`，`--dump` 在输出摘要前非零退出。
- 修复 `reconstruct_case` 修改输入事件中方案状态的问题，回放现在不修改源事件对象。
- 补充 HTTP 方法、路径白名单、异常输入与源事件不变性测试。

## 固定内容

- 六个离线原型与六份策展事件快照，共 192 条事件、17 个轮次；
- 只读 Web 回放：案例切换、指标趋势、轮次折叠与事件过滤；
- 目标产品设计、当前/目标架构图、ER/时序图与五个案例过程图；
- Python 启动脚本、可移植制图脚本、依赖与忽略规则；
- JSONL、回放、HTTP 安全边界和可选的真实原型隔离测试。

## 有意的边界

- 服务端不提供 `/api/run` 和 `/api/action` 的写入能力；其他写方法也不应被解释为支持写入。
- 插件版为 Host-only 只读适配，不含 Client 页面或侧边栏入口；不调用 DeepSeek 模型、不执行训练，不开放任意文件路径或任意命令。
- 不包含其他项目、真实用户会话、日志/PID、备份、缓存或个人凭据。
- Super-Agent 编排、远端 Agent、自动报告与知识检索仍是目标设计，不属于本版本能力。
- “复现”限定为已验证配置下重建演示指标，不代表 JSONL 字节级不变或已捕获真实 Git commit。

## 验证记录

实际执行的命令、环境、通过/跳过项和限制统一记录在 `docs/测试报告.md`，插件自身的安装和检查记录见其 README。未实际运行的浏览器 E2E、其他平台或 CI 不列为已通过。

六个原型隔离重跑会验证：

1. 27 / 18 / 27 / 36 / 42 / 42 条事件，共 192 条；
2. 3 / 2 / 3 / 4 / 2 / 3 个轮次，共 17 轮；
3. 所有 `run.completed` 指标在既定容差内一致；
4. 原始六份 JSONL 的 SHA-256 在测试前后不变。

## 发布状态与后续

已完成：

1. 采用 MIT，版权人 `YueQiandesedianzi`；
2. 仓库定名 `ml-workbench-readonly-preview`，私有远端 `YueQiandesedianzi/ml-workbench-readonly-preview`；
3. 隔离原型、MMS 集成、真实契约运行、图表布局与重叠、界面自检均已纳入测试与 CI。

公开（改为 public 或对外分发）前仍需：

1. 在干净克隆安装并启动独立 Web 与插件版，运行全部检查（本次仅在本地做过一次克隆校验）；
2. 补做非 Chrome 浏览器与人工视觉评审；
3. 核实数据来源与素材授权，确认上游快照的分发方式；
4. 若恢复交互或公网能力，重新完成完整安全审查；`docs/方案-阶段3-写回.md` 描述了写回能力的权限与审计前提。
