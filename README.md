# 机器学习建模探索工作台

> 用可回放的事件，而不是孤立指标，呈现机器学习建模中的 **方案 → 实验 → 结论 → 决策**。

**交付基线 `v0.1.0-readonly-preview`** · 6 个策展案例 · 192 条事件 · 17 个迭代轮次

一个不需要数据库、不需要前端构建、只监听回环地址的**只读研究档案**：六个真实执行过的建模原型以事件快照形式留档，
配套标准库 HTTP 回放器、DeepSeek Harness 只读插件，以及与
[`materials-modeling-skills`](docs/集成方案-materials-modeling-skills.md) 门禁契约的只读对接。

![当前交付架构](docs/assets/机器学习建模探索工作台-当前交付架构图.png)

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

---

## 这是什么，不是什么

| 已实现 | 说明 |
| --- | --- |
| 六份策展 JSONL 快照 | 案例切换、轮次展开、指标趋势、事件过滤，共 192 条事件 / 17 轮 |
| 标准库只读 Web 服务 | `ThreadingHTTPServer` + 原生 HTML/CSS/JS，无构建步骤 |
| 六个离线原型 | 可在隔离临时目录中重跑并核对事件数、轮次与指标 |
| MMS 真实项目门禁视图 | 只读呈现 R0–R11 门禁位置、blockers、工件哈希与快照自带校验输出 |
| 契约驱动原型 | 信贷与 CV/集成原型按冻结 `model_execution_contract.json` 切分，训练前强制分组泄漏校验 |
| DeepSeek Harness 插件 | Host-only 只读资源，复用同一回放逻辑与事实数据 |

| 明确未提供 | 说明 |
| --- | --- |
| 在线训练、人工写入、远端 Agent 执行 | 公开服务 `POST` 一律 405，其他未支持方法 501 |
| 多用户、权限系统、公网部署 | 服务仅监听 `127.0.0.1`，不是产品级部署方案 |
| 门禁“通过/不通过”裁决 | 门禁位置由 `current_gate` 推断，界面显式标注“不等于已验收” |
| Super-Agent 编排、知识检索、自动报告 | 属[目标设计](docs/机器学习建模探索工作台-产品设计文档.md)，不是当前实现清单 |

产品设计文档描述长期目标；实际功能以本 README、源码与[测试报告](docs/测试报告.md)为准。
仓库已推送至私有远端（分支 `main`），**未打 tag、未建 Release**。

---

## 三种使用入口

### 1. 独立 Web 回放器（六个策展案例）

```bash
python frontend/server.py              # 默认 8000
python frontend/server.py 8001         # 指定端口
```

浏览器打开 <http://127.0.0.1:8000>，`Ctrl+C` 停止。

> `frontend/index.html` 依赖 Python API，不能脱离服务双击使用，也不能用 GitHub Pages 替代该服务。

### 2. 真实项目门禁视图（MMS 只读对接）

```bash
# 指定 MMS 项目根目录（含 planning/research_manifest.json）
python frontend/server.py --project tests/fixtures/mms_credit

# 可配置多个项目；也可用环境变量 WORKBENCH_PROJECT（路径分隔符分隔）
WORKBENCH_PROJECT=/path/to/project python frontend/server.py
```

界面侧边栏出现“真实项目”入口，展示门禁位置、`allowed` 开关、blockers、`next_action`、
canonical 工件存在性与 sha256，以及上游三个校验脚本的实际输出。规则：

- 工件名必须命中白名单（canonical 清单 ∪ `research_manifest.artifacts` 声明），拒绝穿越、绝对路径与符号链接；
- 只读取、只呈现，**不写入项目目录**，也不提供“通过门禁”按钮；
- 上游校验脚本以子进程运行，输出经过路径脱敏与长度截断。

### 3. DeepSeek Harness 插件（Host-only）

插件源码与说明见 [`plugins/deepseek-workbench/`](plugins/deepseek-workbench/README.md)：向 Harness 注册
`GET /_dsh/ml-workbench/cases`，复用同一回放逻辑与事实数据，不调用模型、不执行训练、不写入事件。
**当前不含 Client 页面**，因此不会在侧边栏新增入口。

---

## 界面预览

| 桌面回放 | 移动端回放 | 真实项目门禁 |
| --- | --- | --- |
| ![桌面布局](docs/assets/机器学习建模探索工作台-界面预览-桌面.png) | ![移动端布局](docs/assets/机器学习建模探索工作台-界面预览-移动端.png) | ![门禁视图](docs/assets/机器学习建模探索工作台-界面预览-门禁视图.png) |

三张截图均由浏览器冒烟脚本通过 Chrome DevTools Protocol 自动捕获（1440×1120 与 390×844），
与[测试报告](docs/测试报告.md)第 8、9 节结果对应；图中内容来自合成数据案例，不含真实个人信息。

---

## 六个演示案例

| 案例 | 探索内容 | 事件 / 轮次 | 展示重点 |
| --- | --- | ---: | --- |
| 最小骨架 | 事件源、方案审批与权限护栏；合成占位指标 | 27 / 3 | Val-AUC 0.7328 → 0.7648 |
| 乳腺癌调参 | scikit-learn 内置乳腺癌数据；逻辑回归调 C | 18 / 2 | Val-AUC 0.9826 → 0.9915 |
| 特征工程 | 多项式交互、特征选择与模型比较 | 27 / 3 | Val-AUC 0.6057 → 0.8854 |
| 信贷泄漏检测 | 不平衡、缺失、高基数与目标编码 | 36 / 4 | 检出异常 ROC-AUC 0.9316 并纠正泄漏 |
| 方案推荐 | 任务画像、批量尝试、裁剪精修 | 42 / 2 | 多方案负结果与收敛停止 |
| CV 与集成 | 三折交叉验证、多模型家族与融合 | 42 / 3 | 平均融合 0.7979 < 最优单模型 0.8010 |
| **合计** | **六个案例** | **192 / 17** | 六份随仓库提交的只读快照 |

乳腺癌案例只保存聚合配置与指标，不含患者记录；其余案例使用脚本生成的合成数据，不对应真实客户或个人。

---

## 架构与数据流

```text
六个离线原型（可选、隔离重跑）        MMS 项目目录（canonical 工件）
        │ 生成 / 策展                   │ research_manifest / split_protocol
        ▼                               │ model_execution_contract / decisions
   events*.jsonl（事实源）              ▼
        │ parse_events            frontend/mms.py（只读门禁适配）
        ▼                               │ 调用快照自带校验脚本
   reconstruct_case（纯函数回放）       ▼
        │                     GET /api/project（门禁板 + 工件哈希）
        ┌───────┴────────┐               │
        ▼                ▼               ▼
只读 HTTP API / 静态页   Harness Host   原生 Web UI 的“真实项目”视图
        ▼                ▼
原生 Web UI              Harness 前端消费只读 JSON
```

- **事实层**：根目录六份 `events*.jsonl` 是策展演示输入，不是运行缓存。
- **回放层**：`frontend/server.py` 的 `reconstruct_case` 聚合 Plan / Task / Run / Finding / Decision / Round，纯函数、不修改源事件。
- **契约层**：`workbench_contract.py` 让原型读取冻结合同、训练前跑分组泄漏校验、在事件中记录 `contract_id` / `protocol_hash`。
- **入口层**：`GET /api/cases`、`GET /api/case?name=`、`GET /api/project`、`GET /api/project/artifact` 与 Harness Host 路由。

模块职责与图例见[架构说明](docs/架构说明.md)。

---

## 与 materials-modeling-skills 的集成（阶段 1 + 2）

上游 v0.2 以 **vendor 只读快照**进入仓库（[`integrations/`](integrations/README.md)，67 个文件，`MANIFEST.json` 提供逐文件 sha256），
工作台只负责读取与呈现，门禁与契约的解释权仍在上游 `AGENTS.md`。设计与验收对照见[集成方案](docs/集成方案-materials-modeling-skills.md)。

**只看不写（阶段 1）**：门禁板呈现 `current_gate`、`allowed`、blockers、`next_action`、工件哈希与三个校验脚本输出。

**契约驱动（阶段 2）**：

```bash
# 真实契约运行默认跳过；显式开启后执行两个原型（需要 numpy / scikit-learn）
WORKBENCH_RUN_CONTRACTS=1 python -m unittest tests.test_mms_integration.ContractRunTests -v

# 或在临时副本中手动运行——不要在留档目录直接跑，脚本会删除同名日志
python workbench_prototype_credit.py \
  --contract tests/fixtures/mms_credit/planning/model_execution_contract.json
```

行为要点：

- 合同状态不是 `READY`、分配未覆盖全部行、或分组键跨角色时，原型**以非零码退出且不写事件日志**；
- 信贷案例按 `segment_id` 分组留出，四轮 PR-AUC 为 **0.2025 / 0.2143 / 0.5279 / 0.2003**——第 3 轮的全量目标编码仍表现为异常升高，但跨组泄漏已不可能被当成合法切分；
- CV/集成案例内层 3 折只在 `outer_train` 内进行，另产出 `roc_auc_holdout`，融合改用冻结留出集评估；
- 未传 `--contract` 时，两个原型与既有基线逐项一致，六份快照哈希不变。

**阶段 3（写回 `decisions.jsonl`、自动更新 manifest、claim 冻结）未实现**：需要新的权限模型与审计设计，与当前只读边界冲突。

---

## 测试与复现

| 层次 | 命令 | 覆盖内容 |
| --- | --- | --- |
| 只读与集成回归 | `python -m unittest discover -s tests -v` | JSONL 关联、六案例回放、HTTP 边界与安全头、路径穿越、发布完整性、vendor 哈希、门禁白名单与只读性 |
| 真实契约运行 | `WORKBENCH_RUN_CONTRACTS=1 python -m unittest tests.test_mms_integration.ContractRunTests -v` | 合同留痕、泄漏分配被拒绝、留出指标与冻结融合 |
| 六原型隔离重跑 | `python tests/test_release.py -v --run-prototypes` | 逐案核对事件数 / 轮次 / 指标，并校验原始 JSONL 哈希不变 |
| 发布完整性预检 | `python frontend/server.py --dump` | 缺快照时非零退出，不把缺失伪装成健康空案例 |
| 前端语法（可选） | `node --check frontend/app.js` | Node 只用于开发检查，不是运行依赖 |

> **不要直接对唯一留档运行根目录原型。** 基础案例以追加模式写入，另外五个案例会先删除同名日志再重建。
> 始终使用临时副本或上述隔离测试；冻结 fixture 由 `python scripts/make_credit_contract_fixture.py` 从同一数据生成过程派生。

重新生成架构图（覆盖 `docs/assets/` 同名文件）：

```bash
python -m pip install -r requirements-dev.txt
python scripts/_gen_architecture.py     # 当前架构 + 目标架构，含 SVG 与布局自检
python scripts/_gen_er.py
python scripts/_gen_sequence.py
python scripts/_gen_process_all.py
```

本次实际环境、通过/跳过项与限制见[测试报告](docs/测试报告.md)；这里不把未运行的 CI、浏览器自动化或其他平台验证写成“已通过”。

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
├── scripts/
│   ├── _gen_architecture.py            # 当前架构与目标架构，可重复制图
│   ├── _gen_er.py / _gen_sequence.py / _gen_process_all.py
│   └── make_credit_contract_fixture.py # 生成冻结契约 fixture
├── docs/
│   ├── 架构说明.md / 开发说明.md / 测试报告.md
│   ├── 集成方案-materials-modeling-skills.md
│   ├── 机器学习建模探索工作台-产品设计文档.md
│   └── assets/                         # 架构/ER/时序/案例过程图与界面预览截图
├── tests/                              # 发布、HTTP、MMS 集成与隔离原型测试
│   └── fixtures/                       # 冻结契约 fixture（泄漏变体运行时派生）
└── .github/workflows/check.yml
```

维护约定、命令与 MMS 集成细节见[开发说明](docs/开发说明.md)；发布前置事项见 [`PUBLISH_CHECKLIST.md`](PUBLISH_CHECKLIST.md)。

---

## 致谢

感谢**玻尔（Bohrium）**提供的 token 支持，使本项目的原型重跑、指标核对与文档验证得以完成。

> 该致谢仅说明资源支持，不代表玻尔对本项目内容、结论或发布的背书；文中数据为合成数据或 scikit-learn 自带公开数据，与玻尔无关。

## 数据、素材与许可证

- Breast Cancer Wisconsin (Diagnostic) 数据由 scikit-learn 自带；快照只包含聚合指标与配置。
- 六份展示日志已在发布前做常见密钥、邮箱与本机路径检查。
- 架构图由仓库脚本重绘；ER、时序与案例过程图由仓库脚本或生成流程制作。公开前仍应由作者确认素材与引用授权。
- 界面预览截图由浏览器冒烟脚本自动生成，展示合成数据案例，不含真实个人信息；重新生成时不得替换为真实用户数据。
- `integrations/materials-modeling-skills/` 是上游 v0.2 的只读快照（MIT，上游版权人未署名），保留 `MANIFEST.json` 供逐文件校验；本仓库不主张其版权。
- 仓库提供 MIT 许可证文本示例，但 [`LICENSE`](LICENSE) 仍有版权人占位符。**正式公开前请确认许可证选择并替换真实版权人；添加 MIT 文本本身不等于已完成授权决定。**
