# 与 materials-modeling-skills 的集成方案（阶段 1 + 2 已实施）

> 状态：**阶段 1 与阶段 2 已实施并通过测试；阶段 3（双向闭环写回）仍未实施，需另行决策。**
> 实施结果与验收证据见本文 §10；测试记录见 [测试报告](测试报告.md) 第 9 节。
> 对比基准：本地只读交付 `v0.1.0-readonly-preview`（下称 **工作台 / WB**）与远端 `YueQiandesedianzi/materials-modeling-skills` v0.2（下称 **技能套件 / MMS**，MIT）。
> 本文中的 WB 文件路径相对项目根目录；MMS 路径相对套件根目录。

## 0. 结论先行

两者不是同类产品，因此结合方式不是“合并功能”，而是**分层**：

- **MMS 提供政策与契约**：R0–R11 门禁、canonical artifacts、schema、纯标准库校验脚本，且明确“不内置训练框架、不做状态仪表盘”。
- **WB 提供可观测与事件账本**：append-only 事件流、纯函数回放、只读 Web/插件入口、可隔离重跑的真实原型。

推荐路线：**阶段 1 只读合流 → 阶段 2 契约驱动原型 → 阶段 3（另议）双向闭环**。
阶段 1+2 完成后，工作台从“事后讲述一次泄漏事故”升级为“在冻结契约约束下运行、并把门禁状态与阻塞项作为证据呈现”；同时**不破坏现有只读边界**。

## 1. 现状对比

| 维度 | 工作台（WB） | 技能套件（MMS） |
| --- | --- | --- |
| 定位 | 只读回放 + 六个离线原型 + 演示 UI | 科研门禁契约与审计 skill 套件 |
| 状态源 | 六份策展 `events*.jsonl`（192 事件 / 17 轮） | `planning/research_manifest.json` + canonical artifacts |
| 执行能力 | 六个原型可隔离重跑（scikit-learn） | **不执行任何训练**，只定义合同 |
| 校验能力 | 发布完整性、HTTP 边界、回放纯函数、指标复算 | manifest/合同/分组泄漏校验、skill 树一致性 |
| 数据谱系 | 隐含在同一案例数据里，未显式登记 | `sample_registry.csv` + `lineage_graph.json`，独立样本定义强制 |
| 切分与泄漏 | 原型内部随机/CV 切分；泄漏是**演示叙事** | `split_protocol.json` 冻结 + `check_group_leakage.py` 强制 |
| 决策记录 | `decision.*` 事件（有 actor/理由/证据） | `planning/decisions.jsonl`，明确人类专属决策清单 |
| 前端 | 原生 HTML/CSS/JS 只读页面 + Host-only 插件 | 无 UI；AGENTS.md 明确“不要以仪表盘推断完成度” |
| 依赖 | 仅 Python 标准库（重跑原型另需 numpy/sklearn） | 校验脚本**纯标准库**；schema 为 JSON Schema 文档 |
| 许可证 | MIT，版权人 `YueQiandesedianzi` | MIT，`Copyright (c) 2026` 未署名 |

关键结论：**依赖形态兼容**——MMS 的 `scripts/*.py` 只用 `argparse/json/csv/pathlib`，可与 WB 的 stdlib-only 后端直接共进程调用，不需要引入 `jsonschema`。

## 2. 可对接的接口面

### 2.1 MMS 侧（稳定契约）

| 接口 | 用途 |
| --- | --- |
| `planning/research_manifest.json` | 当前门禁、状态、allowed 开关、blockers、next_action |
| `planning/decisions.jsonl` | 人类决策账本（推理目标、盲测角色、方法选择、claim 范围等） |
| `data/registry/sample_registry.csv` + `lineage_graph.json` | 独立样本与谱系层级 |
| `planning/validation/split_protocol.json` + `split_assignments.csv` | 冻结的泛化目标、分组切分、折内安全范围 |
| `data/features/feature_manifest.json` | 特征来源类型、单位、折内规则、泄漏状态 |
| `planning/model_execution_contract.json` | 训练代码必须遵守的机器合同 |
| `results/validation/benchmark_summary.json`、`results/external_validation/*`、`results/frozen/frozen_numbers.json`、`claims/*` | 基准、外部验证、冻结数字与 claim 证据矩阵 |
| `scripts/validate_research_manifest.py <manifest>` | 门禁一致性（如 R2 前 `model_training` 必须为 false） |
| `scripts/validate_model_execution_contract.py <contract> --root <dir>` | 合同与产物存在性/一致性 |
| `scripts/check_group_leakage.py <assignments> --group-key K [--group-key K2]` | 分组键不得跨 outer role |
| `MANIFEST.json` | v0.2 全部文件 sha256，用于 vendor 完整性校验 |
| `AGENTS.md` | 政策源；集成后的行为准则 |

### 2.2 WB 侧（现有能力，尽量不改语义）

- 事件类型：`plan.proposed/approved`、`task.created`、`run.completed`、`run.reproducibility_verified`、`finding.proposed/confirmed`、`decision.*`、`round.closed`。
- 回放核心：`frontend/server.py` 的 `reconstruct_case`（纯函数，不修改源事件）。
- 只读入口：`GET /api/cases`、`GET /api/case?name=`、静态资源；POST 405、其余方法 501（本轮已修复连接重置）。
- 插件：Host-only `GET /_dsh/ml-workbench/cases` → `replay.py`。
- 原型：`workbench_prototype*.py`，隔离重跑由 `tests/test_release.py --run-prototypes` 驱动。

## 3. 语义映射（事件 ↔ 门禁 ↔ 工件）

| WB 事件 / 轮次 | MMS 门禁 | MMS 工件 |
| --- | --- | --- |
| 项目初始化、研究问题 | R0 / R1（外部 `gap-to-topic`、`research-design-helper`） | `research_manifest.json` 初始状态 |
| （新增）`lineage.audited` | R2 | `sample_registry.csv`、`lineage_graph.json` |
| （新增）`protocol.frozen` | R3 | `split_protocol.json`、`split_assignments.csv`、`protocol_hash` |
| （新增）`features.declared` | R4 | `feature_manifest.json` |
| （新增）`contract.ready` | R4.5 | `model_execution_contract.json` |
| `plan.proposed` 的候选与风险探针 | R5（外部 method-selector） | 方法卡（外部） |
| `plan.approved`（`by` 为人类） | R5.5 人类决策 | `decisions.jsonl` |
| `task.created`（`input/output_contract`） | R6 | 代码与运行记录 |
| `run.completed`（config/seed/metrics/hash） | R6 / R7 | `results/experiments/`、`benchmark_summary.json` |
| `run.reproducibility_verified` | R6 复现项 | 运行记录 |
| `finding.proposed/confirmed` | R7 → R10 | 证据与 claim 分级（`association` … `mechanism_supported`） |
| （新增）`external.judged` | R8 | `external_validation_summary.json` |
| （新增）`next_batch.approved` | R9 | `next_batch` 与审批人 |
| （新增）`claim.frozen` | R10 / R11 | `frozen_numbers.json`、`claim_evidence_matrix.json` |
| `round.closed` | 本轮门禁收口 | 轮次摘要 |

六个现有案例天然对应到 MMS 的关注点：

| 案例 | 对应 MMS 关注点 |
| --- | --- |
| 最小原型 | 事件源与权限护栏（对应 R6 输出合同雏形） |
| 乳腺癌调参 | R1/R6 单假设超参搜索 |
| 特征构建 + 选择 | **R4** 特征来源与折内计算（多项式、互信息选择必须折内） |
| 信贷泄漏检测 | **R3/R4** 目标编码泄漏与分组切分（现为叙事，可改为契约强制） |
| 方案推荐 | **R5/R5.5** 多方案筛选与人类选择 |
| CV 与集成 | **R7** 复杂度阶梯 B0–B5 与不确定性 |

## 4. 三种结合模式

### 模式 A：只读合流（低风险，推荐先做）

- WB 增加“真实项目”只读视图：读取一个 MMS 项目目录，渲染门禁板（R0–R11 状态、blockers、next_action、allowed 开关）、canonical artifacts 的存在性与 sha256、`split_protocol` 摘要、`decisions.jsonl` 时间线。
- 门禁状态**全部来自工件**，UI 只做呈现；不写任何 MMS 文件，不新增写入路由。
- MMS 快照以 vendored 方式进入 WB（见 §6），校验脚本按需调用。

### 模式 B：契约驱动原型（中等风险，科研价值最高）

- 让 `workbench_prototype_credit.py`（泄漏）与 `workbench_prototype_ensemble.py`（CV/集成）从 `model_execution_contract.json` + `split_assignments.csv` 读取切分，**不再自行随机切分**。
- 训练前调用 `check_group_leakage.py`；训练后产出 `benchmark_summary.json` 形态的结果，供对照。
- 事件中新增 `contract_id` / `protocol_hash` / `feature_set_id`，替换当前占位的 `code_commit=abc1234`、`data_hash/env_hash`。
- 结果：WB 演示从“事后发现泄漏”变为“契约不允许泄漏发生”。

### 模式 C：双向闭环（高风险，另议）

- 由 WB 事件流生成/更新 MMS 工件（`decisions.jsonl` 追加、manifest 更新、claim 冻结）。
- 这要求开放写路径，与当前只读边界、现有安全测试（POST 405、无 sessions 写入）直接冲突，需要新的权限模型、审计与并发控制。
- **建议不在本轮范围**，除非明确接受“本地单用户 + 显式 `--write` 开关 + 全量审计”的代价。

## 5. 分阶段任务与验收

### 阶段 0：准备（0.5 天）

1. 固化 MMS 依赖形态：vendor v0.2 到 `integrations/materials-modeling-skills/`，保留 `MANIFEST.json`，新增 `integrations/README.md` 记录来源仓库、版本、拉取时间与 sha256 校验方式。
2. 在 WB 加一个校验入口：对本目录执行 `MANIFEST.json` 全量 sha256 比对，作为可选测试项（默认跳过，避免网络与体积问题）。
3. 明确“政策源不被复制覆盖”：集成层只读取、不改写 MMS 文本。

**验收**：`integrations/` 内容与远端 v0.2 逐文件一致；新增测试在无 vendor 目录时明确跳过而非假通过。

### 阶段 1：只读合流（1.5–2.5 天）

新增/修改：

| 文件 | 改动 |
| --- | --- |
| `frontend/mms.py`（新） | 纯标准库：定位项目目录、读取 manifest、枚举 canonical artifacts（存在性 + sha256）、按白名单读取 JSON/JSONL/CSV 摘要、调用 MMS 校验脚本并解析结果 |
| `frontend/server.py` | 新增 `GET /api/project`（门禁板 + 工件清单）与 `GET /api/project/artifact?name=`（仅 canonical 名单 + manifest `artifacts` 白名单）；保持 POST 405 / 其他 501 / 安全头不变 |
| `frontend/index.html`、`app.js`、`styles.css` | 新增“项目门禁”视图：R0–R11 状态、blockers、next_action、allowed 开关、工件存在性；与现有六案例视图并列，不替换 |
| `plugins/deepseek-workbench/replay.py`、`index.js` | 可选新增 `--project` 支持（沿用同一白名单与来源校验） |
| `tests/test_mms_integration.py`（新） | 以 MMS `examples/dpu_literature`、`examples/teng_waveform` 为 fixture：门禁板与 manifest 一致；未登记路径 404 且不泄露路径；调用前后 fixture sha256 不变；缺工件时明确报错 |
| `README.md`、`docs/架构说明.md`、`docs/开发说明.md`、`docs/测试报告.md` | 增补“真实项目只读视图”的边界表述与验证记录 |

**验收标准**

1. 对 fixture 项目，UI 显示的门禁/阻塞项与 `research_manifest.json` 完全一致，且标注“状态来自工件”。
2. `research_manifest.json` 被故意改坏时，界面显示校验失败信息，不显示“通过”。
3. 任意 `../`、绝对路径、非白名单文件均 404；无 traceback 与本机路径泄露。
4. 全部现有测试保持通过（当前基线：`unittest` 14 项、`--run-prototypes` 8 项）。
5. fixture 目录在测试前后哈希不变。

### 阶段 2：契约驱动原型（3–5 天）

1. 为 `events_credit.jsonl` 案例构造一份最小 `split_protocol.json` + `split_assignments.csv` + `model_execution_contract.json` fixture（放进 `tests/fixtures/`）。
2. 改造 `workbench_prototype_credit.py`：按合同读取分组切分；目标编码只在折内拟合；训练前跑 `check_group_leakage.py`；事件写入 `protocol_hash`/`contract_id`。
3. 改造 `workbench_prototype_ensemble.py`：内层 CV 只在 `outer_train` 内进行，并在冻结留出集上评估（原计划的 `benchmark_summary.json` 输出未落地，留待 R7 完整实现）。
4. 扩展 `tests/test_release.py --run-prototypes`：在隔离副本里校验“无泄漏路径”与“折级结果可复算”。

**验收标准**

1. 把 `split_assignments.csv` 的分组键改成跨 role 后，原型**拒绝运行**并给出可读错误（而不是静默出高分）。
2. 六案例事件数/轮次/指标基线不因改造而漂移（除有意新增的门禁/合同事件需同步更新期望值）。
3. 原始六份 JSONL 若要更新，必须走“新版本快照 + 记录变更理由”，不得原地覆盖。

### 阶段 3（另议）：闭环写回

需要先解决：写权限模型、审计日志、并发、`decisions.jsonl` 的人类归属校验、与现有只读测试的重写。**本方案不建议在阶段 1/2 内触碰**；具体设计见[阶段 3 方案](方案-阶段3-写回.md)。

## 6. 依赖与兼容策略

- **零新运行时依赖**：MMS 校验脚本纯标准库，可作为模块按路径加载或以子进程调用；WB 后端继续保持 stdlib-only，前端继续无 npm/无 CDN。
- **固化方式**：优先 vendor 快照（可离线、可哈希校验、与当前“无网络可复现”的定位一致）；若要与上游同步，再加一个显式的 `scripts/sync_mms.py`，输出 diff 与 MANIFEST 校验结果，绝不静默覆盖。
- **双 skill 树**：MMS 维护 `.claude/skills` 与 `.codex/skills` 两棵完整副本；若将来为 WB 增加 skill（如“工作台门禁查看”），必须同时更新两棵树并运行 `tests/validate_skill_tree.py`。
- **命名与语言**：WB 文档为中文、代码注释中文；MMS 为英文政策文本。集成层保持“MMS 原文不改、WB 侧中文说明”的分工，避免政策文本出现两套措辞。
- **Schema 校验深度**：MMS 提供的 JSON Schema 目前不被其自带脚本强制（脚本是手写子集校验）。阶段 1 只复用其脚本口径；是否引入完整 JSON Schema 校验留待阶段 2 评估（会引入依赖，需权衡）。

## 7. 风险与边界

| 风险 | 说明 | 处置 |
| --- | --- | --- |
| 仪表盘越权 | MMS AGENTS.md 明确“不要用仪表盘推断完成度” | WB 视图只呈现工件证据并显示来源路径/哈希，不提供“标记通过”按钮 |
| 只读边界被侵蚀 | 模式 C 需要写路径 | 阶段 1/2 不新增任何写入路由；POST 仍 405 |
| 上游漂移 | MMS 仍在演进（v0.2 为 zip 快照） | vendor + MANIFEST 哈希 + 同步脚本输出 diff；不自动跟随 |
| 术语绑定 | MMS 面向聚合物/材料，WB 是通用 ML 演示 | 集成层用中性的 gate/artifact 术语；材料专属字段（formulation/batch/cycle）只在真实项目视图出现 |
| 许可证与署名 | 两侧 LICENSE 均有版权人占位（MMS 为 `Copyright (c) 2026` 无署名） | 公开前统一确认署名与许可证选择 |
| 声称风险 | 改造后容易把“契约就绪”说成“模型有效” | 沿用 MMS 的证据分级；UI 明确区分 `contract READY` 与 `validation PASSED` |
| 基线漂移 | 阶段 2 会改动事件内容 | 冻结期只新增事件类型与字段，不改既有 192 条；如需变更走版本化快照 |

## 8. 待你决策（2026-11-13 已决部分）

| 事项 | 决策 | 状态 |
| --- | --- | --- |
| 1. 集成深度 | 阶段 1 + 阶段 2 | ✅ 已实施（见 §10） |
| 2. MMS 引入方式 | vendor 快照 + `MANIFEST.json` 哈希校验 | ✅ 已实施 |
| 3. 是否新增“真实项目”案例类型 | 不新增案例，改为并列的“真实项目”视图 | ✅ 已实施 |
| 4. 写回是否永远不做 | 本轮明确不做 | ⏸ 阶段 3 另议 |
| 5. 仓库关系 | 保持两个独立仓库 + 集成目录 | ✅ 沿用 |
| 6. 领域取向 | 集成层保持通用术语 | ✅ 沿用 |

## 9. 明确不做

- 不把 MMS 的门禁政策复制成 WB 的第二份规范文本；
- 不在 WB 内实现训练框架或取代 package skills；
- 不让 WB 的 UI 成为状态权威，也不提供“一键通过门禁”；
- 不在阶段 1/2 引入 npm、CDN、数据库或第三方运行时依赖；
- 不在没有人类决策记录的情况下，代替研究者选择推理目标、盲测角色或 claim 强度。

## 附录：本次对比所用材料

- 远端仓库：`https://github.com/YueQiandesedianzi/materials-modeling-skills`（分支 `main`，含 `README.md` 与 `materials-modeling-skills-v0.2.zip`）。
- 比对完成后，上游 v0.2 已按 §10 以只读快照形式落入 `integrations/materials-modeling-skills/`（67 个文件，含 `MANIFEST.json` 哈希）；工作区外的临时解包副本已清理，不再保留。
- 实测：`python scripts/validate_research_manifest.py examples/dpu_literature/planning/research_manifest.json` → `PASS`（在快照内可直接复现）。

## 10. 实施结果（2026-11-13）

已按 §8 的决策实施：**阶段 1 + 阶段 2**，MMS 以 **vendor 快照**引入。

### 10.1 交付物

| 交付物 | 位置 | 说明 |
| --- | --- | --- |
| MMS v0.2 只读快照 | `integrations/materials-modeling-skills/` | 67 个文件与上游 `MANIFEST.json` 逐文件一致 |
| 快照维护说明 | `integrations/README.md` | 来源、版本、哈希校验命令、只读规则、拉取记录 |
| 只读门禁适配层 | `frontend/mms.py` | 纯标准库：manifest 解析、工件枚举与哈希、白名单读取、校验脚本调用 |
| 门禁 API | `frontend/server.py` | `GET /api/project`、`GET /api/project/artifact`；`--project` / `WORKBENCH_PROJECT` |
| 门禁视图 | `frontend/index.html`、`app.js`、`styles.css` | 侧栏“真实项目”入口 + R0–R11 门禁板、阻塞项、校验输出、工件哈希、决策记录 |
| 契约适配层 | `workbench_contract.py` | 加载合同、训练前泄漏校验、冻结切分、合同留痕 |
| 契约驱动原型 | `workbench_prototype_credit.py`、`workbench_prototype_ensemble.py` | `--contract` 模式；默认模式与基线完全一致 |
| 冻结 fixture | `tests/fixtures/mms_credit`、`tests/fixtures/mms_ensemble` | 分配文件与原型 `row_id` 一一对应 |
| fixture 生成器 | `scripts/make_credit_contract_fixture.py` | 从同一数据生成过程派生，避免手工漂移 |
| 集成测试 | `tests/test_mms_integration.py` | vendor、门禁视图、白名单、只读、契约运行与拒绝路径 |
| CI | `.github/workflows/check.yml` | 增加 `WORKBENCH_RUN_CONTRACTS=1` 的集成测试步骤 |

### 10.2 验收对照

| §5 验收标准 | 结果 |
| --- | --- |
| 门禁/阻塞项与 manifest 一致，并标注“状态来自工件” | 通过：`test_view_is_artifact_derived`；前端显示来源与“不等于已验收”提示 |
| manifest 被改坏时显示校验失败 | 通过：`test_broken_manifest_is_reported_not_blessed` |
| 穿越、绝对路径、非白名单文件均 404，不泄露路径 | 通过：`test_artifact_allowlist`、`test_artifact_route_rejects_everything_else`、`test_view_does_not_leak_local_paths` |
| 现有测试保持通过 | 通过：`discover` 33 项（29 通过 / 4 跳过）；`--run-prototypes` 8 项全通过 |
| fixture 哈希在测试前后不变 | 通过：`test_project_view_is_read_only` 与 HTTP 测试的类级哈希断言 |
| 分组键跨 role 时原型拒绝运行 | 通过：退出码 2、输出 `group leakage`、不生成事件日志 |
| 六案例指标不漂移 | 通过：`--run-prototypes` 逐项比对 |
| 原始六份 JSONL 不被改写 | 通过：测试类级 SHA-256 断言 + 单独复算 |

### 10.3 与计划的偏差

1. **契约模式的停止条件**：信贷案例在冻结合同下第 1 轮即超过 0.18，会提前结束；为保证对照完整，合同模式把 `success_criteria` 设为 0.9 以跑完四个预声明候选，并在 `goal` 中说明（基线模式不变）。
2. **CV 案例的融合口径**：合同模式下集成改为在冻结留出集上评估（新增 `roc_auc_holdout`），而不是全量 OOF，避免留出集参与选择。
3. **工件预览上限**：JSON 单文件 512 KB、其余 2 MB；CSV 只返回前 50 行并标记截断。`split_assignments.csv` 只提供哈希与截断预览。
4. **未做**：完整 JSON Schema 校验、上游自动同步、阶段 3 写回、真实 Harness 内门禁视图。

### 10.4 仍未完成（阶段 3）

`decisions.jsonl` 写回、manifest 自动更新、claim 冻结仍需新的权限模型与审计设计；当前实现严格保持只读，`POST` 仍为 405。
