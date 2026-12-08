# 机器学习建模探索工作台

> 用可回放的事件，而不是孤立指标，呈现机器学习建模中的 **方案 → 实验 → 结论 → 决策**。

**交付基线 `v0.1.0-readonly-preview`** · 6 个策展案例 · 192 条事件 · 17 个迭代轮次

不需要数据库、不需要前端构建、只监听回环地址的**只读研究档案**：六个真实执行过的建模原型以事件快照留档，
配套标准库 HTTP 回放器、DeepSeek Harness 只读插件，以及与
[`materials-modeling-skills`](docs/集成方案-materials-modeling-skills.md) 门禁契约的只读对接与契约驱动原型。

![当前交付架构：离线原型 → 事件快照 → 纯函数回放 → 三条只读入口](docs/assets/机器学习建模探索工作台-当前交付架构图.png)

<p align="center"><sub>▲ 当前交付架构（由 <code>scripts/_gen_architecture.py</code> 生成，可重复制图）</sub></p>

---

## 一分钟上手

```bash
# 1) 不启动服务，检查六案例完整性与摘要（退出码非 0 即发布内容不完整）
python frontend/server.py --dump

# 2) 启动只读回放器，浏览器打开 http://127.0.0.1:8000
python frontend/server.py

# 3) 跑完整回归（仅标准库；真实原型与契约运行见“测试与复现”）
python -m unittest discover -s tests -v
```

**环境：** Python 3.10+。只读回放与门禁视图只使用标准库，不需要 Node、npm、数据库、CDN 或模型 API Key；
只有重跑六个原型额外需要 NumPy 与 scikit-learn（见 [`requirements.txt`](requirements.txt)）。
Windows 可直接运行 `frontend/start_server.bat`，其他平台把 `python` 换成 `python3`。

页面支持 URL 深链：`http://127.0.0.1:8000/#case=<事件文件名>` 直达指定案例（如 `#case=events_credit.jsonl`），
`#project` 直达门禁视图（需服务以 `--project` 启动）；刷新、前进/后退与分享链接都会保留当前视图。
顶栏「使用指南」弹窗说明三档阅读顺序（趋势 → 轮次 → 事件账本）与“已复算”等术语的边界。

### 运行 PU 预聚体黏度案例

从[作者固定版本仓库](https://github.com/joepugar/viscosity-modeling/tree/57ede2b22f964a99d6467d627236c37d0a7231d2)取得
`FeatureSpaces.xlsx` 和 `ViscTempData.xlsx`，放入本地 `workbooks`。安装运行依赖后，在仓库根目录执行下列命令。

```text
python -m pip install -r requirements.txt openpyxl
python -m scripts.prepare_pu_viscosity --source-dir workbooks --output-csv projects/viscosity.csv --provenance projects/viscosity-provenance.json
python -m workbench.pu_viscosity run --csv projects/viscosity.csv --provenance projects/viscosity-provenance.json --projects-root projects --source-dir workbooks
python frontend/server.py 8769 --workbench-project <上一步输出的项目路径>
```

打开[项目对比页](http://127.0.0.1:8769/viscosity)。页面沿固定步骤显示各轮替换内容，勾选轮次即可切换图线，
可展开查看实际导入的随机森林源码，也可下载附有独立回放说明的 ZIP。每轮保留配置、证据和 Git 引用，算法代码由 Git 管理。

已有黏度项目可执行 `python -m workbench.pu_viscosity extend --project <项目路径> --source-dir workbooks` 追加后续轮次。
Andrade 两轮共用冻结划分。第 4 轮每折用训练配方的五个登记点拟合 A/B。第 5 轮改用
`ViscTempData.xlsx` 中该折训练配方的完整原始曲线。两轮都用作者的 PolyTPSA、PPMW 和 IsoISF
三列训练 GPR 预测 B，再以配方的 PolyTg 和固定 A=0.001 Pa·s 重建黏度曲线，并在同一组留出测点比较。
结果页支持在开发留出与训练折外之间切换，查看各配方的实测与预测、残差和实测黏度分布。
配方误差贡献为该组的平方误差除以同一轮次、同一划分的总平方误差。
运行 `python -m workbench.pu_viscosity diagnose-andrade --project <项目路径> --source-dir workbooks`，
可在总图标出第 4、5 轮折外平方误差变化最大的配方，并检查 A/B 拟合与 GPR 预测的影响。诊断沿用已登记轮次与冻结划分。

### 预检三个公开 PU 表格任务

将两份固定版本的作者 CSV 与相应的 `source-manifest.json` 放在同一个来源目录。
预检生成三个独立项目及一个报告，登记 `Tg`、`Density_Level` 和 `Quadrant`。分类按选用输入分组后分层，
每个内折及外层角色均检查类别覆盖。报告列出排除项、重复分组和实际各折分布，供训练前验收。

```text
python -m workbench.public_pu_preflight --source-dir <来源目录> --output-dir <新建的验收目录>
python frontend/server.py 8770 --preflight-report <验收目录>/preflight.json
```

打开[PU 数据冻结预检](http://127.0.0.1:8770/preflight)。报告引用每项任务的协议与 `split_assignments.csv`，
并按 SHA-256 验证来源文件。公开表按相同输入查重，实际配方分组可以沿用另一个已有组号的项目。

### 第 2 阶段：接入模块并运行冻结任务

预检通过后，为同一份报告启用工作台。需要 Git 和 `requirements.txt` 中的运行依赖。
`--stage2-state` 指定验收目录之外的状态目录，首次启动会记录冻结报告的 SHA-256。

```text
python frontend/server.py 8770 --preflight-report <验收目录>/preflight.json --stage2-state <第2阶段目录>
```

打开[模块接入与运行](http://127.0.0.1:8770/stage2)，下载回归、分类或预处理模板。网页接受按模板编写的
`.py` 文件，可以查看源码、修改参数、执行模板检查和独立合成样例试跑。当前模板支持页面列出的
scikit-learn 构造器和参数。确认收录后，源码提交到状态目录下的本地 `modules/modules.git`，
轮次记录所用提交、源码摘要、参数和结果。

选用已收录的算法和可选预处理，在原冻结协议下查看折外及开发验证结果。
预处理随 Pipeline 在每折训练子集拟合，封存测试集留待最终评估。

### 第 3 阶段：历史轮次分支与对比

在运行结果里选中一条记录，点击「从此轮开分支」，或打开[轮次对比](http://127.0.0.1:8770/stage3)。
选择要替换的算法或预处理模块，再运行分支。分支继承父轮的冻结协议、种子、评价方式和其余模块。
流程树沿同一组步骤并排显示历史轮次，以连线标明父子关系。可以单独开启或关闭每轮，也可以收起对比区。
结果展示折外和开发验证指标。

### 从零演练一个模拟任务

模拟 PU 拉伸强度案例包含 60 个配方和每个配方的 3 次重复测量。它用固定种子生成配方、工艺、测量噪声和一次用于演示泄漏检查的目标副本。
生成器登记 6 个模型输入，在冻结前排除目标副本和标识列，并按配方分组。所有数据仅供流程演练。

```text
python -m workbench.synthetic_pu --output-dir <独立演练目录>/acceptance
python frontend/server.py 8771 --preflight-report <独立演练目录>/acceptance/preflight.json --stage2-state <独立演练目录>/state
```

从[模拟数据冻结预检](http://127.0.0.1:8771/preflight)下载原始 CSV，查看字段、分组和内折，再进入模块接入与运行。
可用岭回归作为基线并选用稳健缩放，然后从其历史轮次创建一个随机森林分支。在流程树查看替换的模块与两轮的折外、开发验证结果。

---

## 这是什么，不是什么

| 已实现 | 说明 |
| --- | --- |
| 六份策展 JSONL 快照 | 案例切换、轮次展开、指标趋势、事件过滤，共 192 条事件 / 17 轮；URL 深链分享当前视图 |
| 标准库只读 Web 服务 | `ThreadingHTTPServer` + 原生 HTML/CSS/JS，无构建步骤 |
| 六个离线原型 | 可在隔离临时目录中重跑并核对事件数、轮次与指标 |
| MMS 真实项目门禁视图 | 只读呈现 R0–R11 门禁位置、blockers、工件哈希与快照自带校验输出 |
| 契约驱动原型 | 按冻结 `model_execution_contract.json` 切分，训练前强制分组泄漏校验 |
| DeepSeek Harness 插件 | Host-only 只读资源，复用同一回放逻辑与事实数据 |

| 明确未提供 | 说明 |
| --- | --- |
| 策展案例及 MMS 写入 | 这些预览保持只读。第 2 阶段另有显式启用的本机同源模块及运行接口 |
| 在线训练、远端 Agent 执行 | 原型只能在本机隔离副本中重跑 |
| 多用户、权限系统、公网部署 | 服务仅监听 `127.0.0.1`，不是产品级部署方案 |
| 门禁“通过/不通过”裁决 | 门禁位置由 `current_gate` 推断，界面显式标注“不等于已验收”；写回只记录人类决定 |
| 任意指标的方向判断 | “越高越好”白名单见 `frontend/app.js` 的 `HIGHER_IS_BETTER`（AUC/F1/Accuracy 等）；未收录指标的中位数红绿会显示为中性并标注「方向未知」 |
| Super-Agent 编排、知识检索、自动报告 | 属目标设计，不是当前实现清单（下图琥珀色区域） |

<details>
<summary><b>展开：目标架构（非当前实现）</b></summary>

![Super-Agent 目标架构：琥珀色区域均为规划](docs/assets/机器学习建模探索工作台-SuperAgent架构图.png)

该图依据[产品设计文档](docs/机器学习建模探索工作台-产品设计文档.md)重绘，**琥珀色虚线区域全部是规划**，底部蓝色“当前基线对照”才描述已实现代码。
</details>

产品设计文档描述长期目标；实际功能以本 README、源码与[测试报告](docs/测试报告.md)为准。
v0.2（DSH 回归执行版）的宿主能力核实结果、里程碑拆解与状态矩阵见[实施计划](docs/v0.2-实施计划.md)。
本仓库已推送至私有远端（分支 `main`），发布标签见 [Releases](https://github.com/YueQiandesedianzi/ml-workbench-readonly-preview/releases)。

---

## 三种使用入口

| 入口 | 命令 | 说明 |
| --- | --- | --- |
| 独立 Web 回放器 | `python frontend/server.py` | 六案例切换、轮次、指标趋势、事件账本 |
| 真实项目门禁视图 | `python frontend/server.py --project tests/fixtures/mms_credit` | 只读呈现 MMS 门禁与工件；也可用 `WORKBENCH_PROJECT` |
| Harness 插件（Host-only） | 见[插件 README](plugins/deepseek-workbench/README.md) | `GET /_dsh/ml-workbench/cases`，不含 Client 页面 |

```mermaid
flowchart LR
    subgraph SRC["事实与契约"]
        E["events*.jsonl<br/>六份策展快照"]
        M["MMS 项目工件<br/>manifest / protocol / contract"]
    end
    E --> R["reconstruct_case<br/>纯函数回放"]
    R --> API["GET /api/cases<br/>GET /api/case"]
    R --> HOST["Harness Host 路由"]
    M --> MMS["frontend/mms.py<br/>只读门禁适配"]
    MMS --> PROJ["GET /api/project<br/>门禁板 + 工件哈希"]
    API --> UI["原生 Web UI"]
    PROJ --> UI
    HOST --> CLI["Harness 前端消费只读 JSON"]
    MMS -.->|"子进程调用上游校验脚本"| CHK["validate_* / check_group_leakage"]
```

> `frontend/index.html` 依赖 Python API，不能脱离服务双击使用，也不能用 GitHub Pages 替代该服务。
> 门禁视图的工件名必须命中白名单（canonical 清单 ∪ `research_manifest.artifacts` 声明），拒绝穿越、绝对路径与符号链接，且**不写入项目目录**。

---

## 界面预览

<table>
<tr>
<td width="44%" align="center"><img src="docs/assets/机器学习建模探索工作台-界面预览-桌面.png" width="100%" alt="桌面端回放界面" /><br/><sub>桌面：案例列表 · 指标趋势 · 事件账本</sub></td>
<td width="20%" align="center"><img src="docs/assets/机器学习建模探索工作台-界面预览-移动端.png" width="100%" alt="移动端回放界面" /><br/><sub>移动端：顶部案例选择</sub></td>
<td width="36%" align="center"><img src="docs/assets/机器学习建模探索工作台-界面预览-门禁视图.png" width="100%" alt="真实项目门禁视图" /><br/><sub>门禁：R0–R11 · 校验输出 · 工件哈希</sub></td>
</tr>
</table>

三张截图均由 [`scripts/_check_ui.mjs`](scripts/_check_ui.mjs) 通过 Chrome DevTools Protocol 自动捕获（1440×1120 与 390×844），
同一环境重复运行可得到逐字节一致的结果，与[测试报告](docs/测试报告.md)第 8、9、10 节结果对应；图中内容来自合成数据案例，不含真实个人信息。

---

## 六个演示案例

| # | 案例 | 事件 / 轮次 | 展示重点 |
| --- | --- | ---: | --- |
| 1 | 乳腺癌调参 | 18 / 2 | Val-AUC 0.9826 → 0.9915 |
| 2 | 特征工程 | 27 / 3 | Val-AUC 0.6057 → 0.8854 |
| 3 | 信贷泄漏检测 | 36 / 4 | 检出异常 ROC-AUC 0.9316 并纠正泄漏 |
| 4 | 方案推荐 | 42 / 2 | 多方案负结果与收敛停止 |
| 5 | CV 与集成 | 42 / 3 | 平均融合 0.7979 < 最优单模型 0.8010 |
| — | 最小骨架 | 27 / 3 | 事件源、方案审批与权限护栏（合成占位指标） |
| **合计** | **六个案例** | **192 / 17** | 六份随仓库提交的只读快照 |

<table>
<tr>
<td width="50%" align="center"><img src="docs/assets/案例1过程-乳腺癌诊断.png" width="100%" alt="乳腺癌诊断案例过程" /><br/><sub>案例 1 · 真实数据上的超参搜索</sub></td>
<td width="50%" align="center"><img src="docs/assets/案例2过程-特征构建+特征选择.png" width="100%" alt="特征构建与选择案例过程" /><br/><sub>案例 2 · 多项式交互 + 互信息选择</sub></td>
</tr>
<tr>
<td align="center"><img src="docs/assets/案例3过程-信贷违约.png" width="100%" alt="信贷违约案例过程" /><br/><sub>案例 3 · 不平衡 / 缺失 / 高基数与目标编码泄漏</sub></td>
<td align="center"><img src="docs/assets/案例4过程-方案推荐+多方案试错.png" width="100%" alt="方案推荐案例过程" /><br/><sub>案例 4 · 任务画像、批量尝试与裁剪精修</sub></td>
</tr>
<tr>
<td colspan="2" align="center"><img src="docs/assets/案例5过程-交叉验证+集成融合.png" width="62%" alt="交叉验证与集成案例过程" /><br/><sub>案例 5 · 三折交叉验证与多家族融合</sub></td>
</tr>
</table>

乳腺癌案例只保存聚合配置与指标，不含患者记录；其余案例使用脚本生成的合成数据，不对应真实客户或个人。

---

## 事件模型与回放

```mermaid
flowchart LR
    A["plan.proposed<br/>提出方案与假设"] --> B["plan.approved<br/>人类审批"]
    B --> C["task.created<br/>任务与输入输出契约"]
    C --> D["run.completed<br/>配置 / 种子 / 指标 / 哈希"]
    D --> E["run.reproducibility_verified<br/>函数级复算"]
    D --> F["finding.proposed<br/>结论 / 负结果 / 异常"]
    F --> G["finding.confirmed<br/>人类确认"]
    G --> H["decision.recorded<br/>决策与理由"]
    H --> I["round.closed<br/>轮次归档"]
    I --> A
    style F fill:#fbefed,stroke:#b5524d
    style G fill:#e9f4f1,stroke:#177a73
```

每个 `run` 必须挂在一个 `plan` 的假设下，每个 `decision` 携带理由与证据引用；
负结果与异常是一等公民，不会被过滤掉。

<details>
<summary><b>展开：对象关系图与一次完整运行过程</b></summary>

![对象关系图：Plan / Task / Run / Finding / Decision / Round](docs/assets/机器学习建模探索工作台-对象关系图.png)

![运行过程：一轮探索的事件顺序](docs/assets/机器学习建模探索工作台-运行过程.png)
</details>

`reconstruct_case` 是纯函数：不修改源事件对象，重复调用结果一致（有回归测试约束）。
模块职责与图例见[架构说明](docs/架构说明.md)。

---

## 与 materials-modeling-skills 的集成（阶段 1 + 2）

上游 v0.2 以 **vendor 只读快照**进入仓库（[`integrations/`](integrations/README.md)，67 个文件，`MANIFEST.json` 提供逐文件 sha256）。
工作台只负责读取与呈现，门禁与契约的解释权仍在上游 `AGENTS.md`。设计与验收对照见[集成方案](docs/集成方案-materials-modeling-skills.md)。

```mermaid
flowchart LR
    A["R0-R1<br/>选题与设计"] --> B["R2<br/>数据谱系"] --> C["R3<br/>验证协议冻结"] --> D["R4<br/>特征契约"]
    D --> E["R4.5<br/>执行合同"] --> F["R5-R5.5<br/>方法筛选与人类选择"] --> G["R6<br/>代码与运行审查"]
    G --> H["R7<br/>内部验证"] --> I["R8<br/>外部验证"] --> J["R9<br/>下一批实验"] --> K["R10-R11<br/>claim 冻结与终审"]
    style G fill:#e9f4f1,stroke:#177a73,stroke-width:2px
```

上图是门禁全链路；工作台门禁视图会把 `current_gate` 标为“当前”，并同时声明**这不等于已验收**。

### 契约驱动原型（阶段 2）

```mermaid
sequenceDiagram
    participant Proto as 原型
    participant Contract as workbench_contract
    participant Check as check_group_leakage
    participant Log as events_*.jsonl
    Proto->>Contract: 提供冻结契约路径
    Contract->>Check: 校验分组键是否跨 outer_role
    alt 校验通过
        Check-->>Contract: PASS
        Contract-->>Proto: 冻结切分索引
        Proto->>Log: run.completed 附带 contract_id 与 protocol_hash
    else 校验失败或分配缺行
        Check-->>Contract: group leakage
        Contract-->>Proto: 拒绝运行，退出码 2，不写日志
    end
```

![契约模式对照：默认随机分层 vs 冻结合同分组留出](docs/assets/机器学习建模探索工作台-契约模式对照图.png)

<p align="center"><sub>▲ 信贷案例两种切分口径的 PR-AUC 轨迹（由 <code>scripts/_gen_contract_chart.py</code> 从留档事件与实测值生成）</sub></p>

```bash
# 真实契约运行默认跳过；显式开启后执行两个原型（需要 numpy / scikit-learn）
WORKBENCH_RUN_CONTRACTS=1 python -m unittest tests.test_mms_integration.ContractRunTests -v

# 或在临时副本中手动运行——不要在留档目录直接跑，脚本会删除同名日志
python workbench_prototype_credit.py \
  --contract tests/fixtures/mms_credit/planning/model_execution_contract.json
```

- 信贷案例按 `segment_id` 分组留出，四轮 PR-AUC 为 **0.2025 / 0.2143 / 0.5279 / 0.2003**：第 3 轮的全量目标编码仍表现为异常升高，但跨组泄漏已不可能被当成合法切分；
- CV/集成案例内层 3 折只在 `outer_train` 内进行，另产出 `roc_auc_holdout`，融合改用冻结留出集评估；
- 未传 `--contract` 时，两个原型与既有基线逐项一致，六份快照哈希不变。

**阶段 3（把结果写回 MMS 工件）分三步走**：3.1 `record-decision` 已实现——把人类决策追加进 `planning/decisions.jsonl`，
默认 dry-run、需 `--apply`，带项目锁、写前备份、审计日志与按审计号回滚；**服务端与 UI 仍不暴露写回**（`POST` 405）。
3.2（更新 manifest）与 3.3（落 run 产物、冻结协议）尚未实现，设计稿与待决事项见[阶段 3 方案](docs/方案-阶段3-写回.md)。

```bash
# 预览（不写任何文件），确认后加 --apply
python workbench_contract.py record-decision \
  --project tests/fixtures/mms_credit --actor human-YQDSDZ \
  --decision method_chosen --reason "基线已验证，选择线性加多项式作为主方案" \
  --action redirect --idempotency-key choose-main-1 --target-gate R5.5
```

---

## 测试与复现

| 层次 | 命令 | 覆盖内容 |
| --- | --- | --- |
| 只读与集成回归 | `python -m unittest discover -s tests -v` | JSONL 关联、六案例回放、HTTP 边界与安全头、路径穿越、发布完整性、vendor 哈希、门禁白名单与只读性 |
| 真实契约运行 | `WORKBENCH_RUN_CONTRACTS=1 python -m unittest tests.test_mms_integration.ContractRunTests -v` | 合同留痕、泄漏分配被拒绝、留出指标与冻结融合 |
| 六原型隔离重跑 | `python tests/test_release.py -v --run-prototypes` | 逐案核对事件数 / 轮次 / 指标，并校验原始 JSONL 哈希不变 |
| 写回回归 | `python -m unittest tests.test_writeback -v` | 校验规则、幂等、锁、审计、备份与回滚；确认服务端无写回入口 |
| v0.2 核心（M1） | `python -m unittest tests.test_workbench_m1 tests.test_workbench_metrics -v` | 真实训练、折内预处理、产物完整性、有效候选过滤、独立复算、模型包新进程预测、报告数字可追溯 |
| DSH 宿主侧（只读插件） | `python scripts/_check_dsh_host.py --require` | 插件已加载、六案例 192 事件、M1 项目汇总只读路由、参数白名单 400、非法 Host 403 |
| 图表布局与重叠 | `python scripts/_gen_architecture.py --check`、`python scripts/_check_overlap.py` | 架构图坐标级校验；其余 8 张 matplotlib 图的文本碰撞与越界 |
| 界面自检与截图 | `node scripts/_check_ui.mjs --url http://127.0.0.1:8766 --require-gate --shots` | 案例视图（桌面/移动）与门禁视图的功能断言、DOM 重叠审计、截图复现 |
| 发布完整性预检 | `python frontend/server.py --dump` | 缺快照时非零退出，不把缺失伪装成健康空案例 |
| 前端语法（可选） | `node --check frontend/app.js` | Node 只用于开发检查，不是运行依赖 |

> **不要直接对唯一留档运行根目录原型。** 基础案例以追加模式写入，另外五个案例会先删除同名日志再重建。
> 始终使用临时副本或上述隔离测试；冻结 fixture 由 `python scripts/make_credit_contract_fixture.py` 从同一数据生成过程派生。

### 重新生成本文中的图与截图

```bash
python -m pip install -r requirements-dev.txt
python scripts/_gen_architecture.py       # 当前架构 + 目标架构（SVG + PNG，含布局自检）
python scripts/_gen_contract_chart.py     # 契约模式对照图
python scripts/_gen_er.py                 # 对象关系图
python scripts/_gen_sequence.py           # 运行过程图
python scripts/_gen_process_all.py        # 五个案例过程图

# 三张界面截图（另开一个终端启动服务）
python frontend/server.py 8766 --project tests/fixtures/mms_credit
node scripts/_check_ui.mjs --url http://127.0.0.1:8766 --require-gate --shots
```

改图后建议跑一次布局回归：`python scripts/_gen_architecture.py --check` 与 `python scripts/_check_overlap.py`
（后者会重跑全部 matplotlib 制图脚本、只捕获不落盘，发现文本碰撞时以非零码退出）。
界面自检脚本只依赖 Node 内置能力与 Chrome（可用 `CHROME_PATH` 指定浏览器），不带 `--shots` 时只做断言与重叠审计、不改动仓库里的图片。

本次实际环境、通过/跳过项与限制记录在[测试报告](docs/测试报告.md)；这里不把未运行的 CI、浏览器自动化或其他平台验证写成“已通过”。

---

## 安全与复现边界

- 服务仅监听回环地址；`POST` 一律返回 `405` + `Allow: GET`，其余未支持方法返回 `501`（显式排空请求体，避免连接重置）。
- 响应不含通配 CORS，包含 CSP、`X-Content-Type-Options`、`Referrer-Policy`，动态文本经 HTML 转义。
- 回放不合并个人 `frontend/sessions/`，不创建会话文件；MMS 工件读取严格白名单，不写入被读取的项目。
- 契约模式不会静默降级：泄漏校验失败、合同非 `READY`、分配缺行都会直接拒绝运行。
- “复现”指在已验证环境中以固定配置重建一致的演示指标，不代表 JSONL 字节级不变（时间戳与 UUID 会变化）。
- 原型中的 `code_commit` 仍是 `abc1234` 占位；契约模式补充了 `contract_id` / `protocol_hash`，但尚未捕获真实代码提交。

恢复写接口或公网部署前，必须重新完成鉴权、同源/CSRF 防护、输入与并发限制、错误脱敏及隔离执行。

---

## 项目结构

```text
ml-workbench-readonly-preview/
├── README.md / LICENSE / PUBLISH_CHECKLIST.md
├── requirements.txt / requirements-dev.txt
├── events*.jsonl                       # 六份策展事件快照，共 192 条
├── workbench_prototype*.py             # 六个离线原型
├── workbench_contract.py               # 冻结契约适配：泄漏校验 + 合同留痕
├── frontend/
│   ├── server.py                       # JSONL 解析、事件回放、只读 HTTP 服务
│   ├── mms.py                          # MMS 项目门禁只读适配
│   ├── index.html / app.js / styles.css
│   └── start_server.bat
├── plugins/deepseek-workbench/          # DeepSeek Harness 插件版（Host-only 只读适配）
├── integrations/materials-modeling-skills/  # MMS v0.2 只读快照（MIT，含 MANIFEST 哈希）
├── scripts/                            # 制图、fixture 生成与发布辅助脚本
├── docs/
│   ├── 架构说明.md / 开发说明.md / 测试报告.md
│   ├── 集成方案-materials-modeling-skills.md / 方案-阶段3-写回.md
│   ├── v0.2-实施计划.md
│   ├── 机器学习建模探索工作台-产品设计文档.md
│   └── assets/                         # 架构/ER/时序/案例过程/界面预览/契约对照图
├── tests/                              # 发布、HTTP、MMS 集成与隔离原型测试
│   └── fixtures/                       # 冻结契约 fixture（泄漏变体运行时派生）
└── .github/workflows/check.yml
```

维护约定、命令与 MMS 集成细节见[开发说明](docs/开发说明.md)；发布前置事项见 [`PUBLISH_CHECKLIST.md`](PUBLISH_CHECKLIST.md)。

---

## 致谢

Token 赞助：本项目获得**玻尔（Bohrium）**赞助的 Token 支持，谨致谢意。

公开仓库：[YueQiandesedianzi/ml-workbench-readonly-preview](https://github.com/YueQiandesedianzi/ml-workbench-readonly-preview)。

> 该致谢仅说明资源支持，不代表玻尔对本项目内容、结论或发布的背书；文中数据为合成数据或 scikit-learn 自带公开数据，与玻尔无关。

## 数据、素材与许可证

- Breast Cancer Wisconsin (Diagnostic) 数据由 scikit-learn 自带；快照只包含聚合指标与配置。
- 六份展示日志已在发布前做常见密钥、邮箱与本机路径检查。
- 架构图、对象关系图、运行过程图、案例过程图与契约对照图均由 `scripts/` 下脚本重绘，可重复、可审查；公开前仍应由作者确认素材与引用授权。
- 界面预览截图由浏览器冒烟脚本自动生成，展示合成数据案例，不含真实个人信息；重新生成时不得替换为真实用户数据。
- `integrations/materials-modeling-skills/` 是上游 v0.2 的只读快照（MIT，上游版权人未署名），保留 `MANIFEST.json` 供逐文件校验；本仓库不主张其版权。
- 本仓库以 MIT 许可证发布，版权人为 `YueQiandesedianzi`（见 [`LICENSE`](LICENSE)）；`integrations/materials-modeling-skills/` 的版权归上游作者所有。

许可：MIT，见 LICENSE。
