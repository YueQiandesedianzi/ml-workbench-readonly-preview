# 机器学习建模探索工作台

> 用可回放的事件，而不是孤立指标，呈现机器学习建模中的 **方案 → 实验 → 结论 → 决策**。
>
> **交付基线：`v0.1.0-readonly-preview`** · 6 个案例 · 192 条事件 · 17 个迭代轮次<br>
> 提供独立的只读 Web 回放器、复用同一数据源的 **DeepSeek Harness 插件版**，以及对
> [`materials-modeling-skills`](docs/集成方案-materials-modeling-skills.md) 门禁契约的**只读对接**与契约驱动原型。

![当前交付架构](docs/assets/机器学习建模探索工作台-当前交付架构图.png)

## 先看边界

这是一个**已可运行的只读演示与六个离线建模原型**，不是完整的自主科研平台。

| 能力 | 当前状态 |
| --- | --- |
| 六份策展 JSONL 快照、案例切换、轮次展开、指标趋势、事件过滤 | 已实现 |
| Python 标准库 HTTP 服务与原生 HTML/CSS/JavaScript 页面 | 已实现 |
| DeepSeek Harness 中的只读案例回放 | 插件版（Host-only 只读接口），见下文 |
| 六个原型在隔离临时目录中重新生成事件与指标 | 已实现，需安装科学计算依赖 |
| MMS 真实项目的门禁、阻塞项与工件哈希只读视图 | 已实现，需 `--project` 指定项目目录 |
| 信贷泄漏 / CV 集成两个原型按冻结合同切分并留痕 | 已实现，需 `--contract` 指定合同；训练前强制分组泄漏校验 |
| 在线训练、人工写入、远端 Agent 执行、多用户与权限系统 | 未提供 |
| Super-Agent 编排、知识检索、自动报告、完整环境/代码版本捕获 | 目标设计，未落地 |

本仓库已初始化本地 Git（分支 `main`），**尚未创建远端与发布标签**。本文所称“交付基线”指本地首次提交后的快照；在推送并打 tag 之前，不虚构远端提交号或 GitHub Release。产品设计文档描述长期目标；实际功能以本 README、源码与测试报告为准。

## 两种使用方式

### 方式一：独立 Web 回放器

**环境：** Python 3.10+。只读回放只使用 Python 标准库，不需要 Node、npm、前端构建、数据库、外部 CDN 或模型 API Key。

在项目根目录运行：

```bash
# 不启动服务，检查六个案例的事件数、轮次和实验摘要
python frontend/server.py --dump

# 启动本地服务
python frontend/server.py
```

浏览器打开 <http://127.0.0.1:8000>，按 `Ctrl+C` 停止服务。也可以指定端口：

```bash
python frontend/server.py 8001
```

Windows 可运行 `frontend/start_server.bat`；macOS/Linux 可将 `python` 换成 `python3`。

**注意：** `frontend/index.html` 依赖 Python API，不能脱离服务直接双击使用，也不能用 GitHub Pages 替代该服务。服务只监听 `127.0.0.1`，不应直接暴露到公网。

### 方式二：真实项目门禁视图（MMS 只读对接）

除了六份策展快照，服务还可以只读呈现一个 [`materials-modeling-skills`](docs/集成方案-materials-modeling-skills.md) 项目目录的门禁状态：

```bash
# 指定 MMS 项目根目录（含 planning/research_manifest.json）
python frontend/server.py --project tests/fixtures/mms_credit

# 也可以一次配置多个项目；或用环境变量 WORKBENCH_PROJECT 指定
python frontend/server.py 8001 --project <项目A> --project <项目B>
```

界面侧边栏会出现“真实项目”入口，展示 R0–R11 门禁位置、`allowed` 开关、blockers、`next_action`、canonical 工件的存在性与 sha256，以及快照自带校验脚本的输出。规则要点：

- 门禁位置**由 `research_manifest.current_gate` 推断**，界面明确标注“不等于已验收”；
- 工件读取走白名单（canonical 清单 + manifest 声明的路径），拒绝路径穿越、绝对路径与符号链接；
- **不写入**项目目录，也不提供“通过门禁”按钮；`POST` 仍是 405，其他方法仍是 501。

### 方式三：DeepSeek Harness 插件版

插件源码与独立说明位于 [`plugins/deepseek-workbench/`](plugins/deepseek-workbench/README.md)。它是 **Host-only 只读适配**：向 Harness 注册一个 `GET /_dsh/ml-workbench/cases` 资源，复用同一套回放逻辑与事实数据，不调用 DeepSeek 模型、不执行训练、不写入事件。**当前不附带 Client 页面**，因此不会在侧边栏新增入口，也不会替代独立 Web 页面的浏览界面。

安装与配置请以 [插件版 README](plugins/deepseek-workbench/README.md) 为准；核心要求是提供本项目根目录，使插件能够读取 `frontend/server.py` 与根目录的六份 `events*.jsonl`。插件与独立 Web 版**共享回放逻辑和事实数据**，不是另一份静态截图或模拟页面。

## 界面预览

独立 Web 回放器默认选中“信贷违约 · 泄漏检测”：左侧切换六个案例，中部展示指标趋势与可折叠轮次，右侧是事件账本。

![桌面布局：案例列表、指标趋势与事件账本](docs/assets/机器学习建模探索工作台-界面预览-桌面.png)

窄屏下改为顶部案例选择条，统计卡与事件流纵向排列，不产生横向滚动：

![移动端布局：顶部案例选择与纵向事件流](docs/assets/机器学习建模探索工作台-界面预览-移动端.png)

真实项目视图把门禁、阻塞项、校验输出与工件哈希放在同一页：

![门禁视图：R0-R11 门禁位置、校验输出与工件哈希](docs/assets/机器学习建模探索工作台-界面预览-门禁视图.png)

截图均由浏览器冒烟脚本通过 Chrome DevTools Protocol 自动捕获（1440×1120 与 390×844），与 [测试报告](docs/测试报告.md) 第 8、9 节的冒烟结果对应；图中内容来自合成数据案例，不含真实个人信息。

## 六个演示案例

| 案例 | 探索内容 | 事件 / 轮次 | 展示重点 |
| --- | --- | ---: | --- |
| 最小骨架 | 事件源、方案审批和权限护栏；合成占位指标 | 27 / 3 | Val-AUC 0.7328 → 0.7648 |
| 乳腺癌调参 | scikit-learn 内置乳腺癌数据；逻辑回归调 C | 18 / 2 | Val-AUC 0.9826 → 0.9915 |
| 特征工程 | 多项式交互、特征选择与模型比较 | 27 / 3 | Val-AUC 0.6057 → 0.8854 |
| 信贷泄漏检测 | 不平衡、缺失、高基数与目标编码 | 36 / 4 | 检出异常 ROC-AUC 0.9316 并纠正泄漏 |
| 方案推荐 | 任务画像、批量尝试、裁剪精修 | 42 / 2 | 多方案负结果与收敛停止 |
| CV 与集成 | 三折交叉验证、多模型家族与融合 | 42 / 3 | 平均融合 0.7979 < 最优单模型 0.8010 |
| **合计** | **六个案例** | **192 / 17** | 六份随仓库提交的只读快照 |

乳腺癌案例只保存聚合配置与指标，不包含患者记录。其余案例使用脚本生成的合成数据，不对应真实客户或个人。

## 当前架构与数据流

当前交付有两条入口、一条共同的数据链，外加一层**只读门禁对接**：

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

- **事实层：** `events.jsonl`、`events_sklearn.jsonl` 等六份快照是策展演示输入，不是运行缓存。
- **回放层：** `frontend/server.py` 中的 `reconstruct_case` 将 Plan、Task、Run、Finding、Decision 与 Round 事件重建为页面视图。
- **独立 Web：** `ThreadingHTTPServer` 提供 `GET /api/cases`、`GET /api/case?name=...`、`GET /api/project` 与静态资源。
- **契约层：** `workbench_contract.py` 让信贷与 CV 集成原型读取冻结合同、训练前跑分组泄漏校验、在事件中记录 `contract_id`/`protocol_hash`。
- **插件版：** 通过 Harness Host 插件注册只读资源，复用同一回放函数与事实数据；当前不含 Client 页面。
- **目标架构：** [Super-Agent 目标图](docs/assets/机器学习建模探索工作台-SuperAgent架构图.png) 与 [产品设计](docs/机器学习建模探索工作台-产品设计文档.md) 描述未来编排、Harness 执行、状态与知识层，**不是当前实现清单**。

图例、模块职责和连线路径见 [架构说明](docs/架构说明.md)，集成细节见 [集成方案](docs/集成方案-materials-modeling-skills.md)。

## 测试与复现

### 只读发布检查

```bash
python -m unittest discover -s tests -v
python frontend/server.py --dump
node --check frontend/app.js   # 可选：Node 仅用于开发检查
```

这些检查覆盖 JSONL 数量与关联、六案例回放、HTTP GET、安全响应头、跨源边界、POST 拒绝、路径穿越输入、前端转义与本地文档链接，以及 MMS 集成的 vendor 完整性、门禁视图、工件白名单与只读性。

### 契约驱动原型（阶段 2）

```bash
# 真实契约运行默认跳过；显式开启后才会执行两个原型（需要 numpy / scikit-learn）
WORKBENCH_RUN_CONTRACTS=1 python -m unittest tests.test_mms_integration.ContractRunTests -v

# 或在临时副本中手动运行（不要在留档目录直接跑，脚本会删除同名日志）
python workbench_prototype_credit.py \
  --contract tests/fixtures/mms_credit/planning/model_execution_contract.json
```

冻结 fixture 由 `scripts/make_credit_contract_fixture.py` 从同一数据生成过程派生；分配文件与原型行标识一一对应，泄漏变体由测试在临时目录派生，不随仓库提交。

### 六个真实原型隔离重跑

只读回放无需第三方依赖；重新执行六个原型需要 NumPy 与 scikit-learn：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python tests/test_release.py -v --run-prototypes
```

`--run-prototypes` 会把脚本复制到临时目录，逐案核对事件数、轮次和指标，并检查原始 JSONL 的 SHA-256 在测试前后未改变。

> **不要直接对唯一留档运行根目录原型。** 基础案例以追加模式写入，另外五个案例会先删除同名日志再重建。始终使用临时副本或上述隔离测试。

本次实际环境、命令、通过/跳过项和限制记录在 [测试报告](docs/测试报告.md)。这里不把未运行的 CI、浏览器自动化或其他平台验证写成“已通过”。

### 重新生成图片

```bash
python -m pip install -r requirements-dev.txt
python scripts/_gen_architecture.py
python scripts/_gen_er.py
python scripts/_gen_sequence.py
python scripts/_gen_process_all.py
```

制图脚本会覆盖 `docs/assets/` 中的同名文件。Windows 优先使用微软雅黑；其他平台需准备可用的中文字体或调整脚本字体设置。

## 安全与复现边界

- 独立 Web 服务仅应监听回环地址；所有 POST 请求返回 `405` 和 `Allow: GET`，不是只隐藏写入按钮。
- 响应不返回通配 CORS；包含 CSP、`X-Content-Type-Options` 和 `Referrer-Policy`；动态展示文本经过 HTML 转义。
- 回放不会合并个人 `frontend/sessions/`，也不会创建会话文件。
- 插件版保持相同的只读边界，不应把案例文件名扩展为任意文件读取接口。
- **MMS 项目视图只读**：工件读取限定在白名单（canonical 清单 + manifest 声明），拒绝穿越、绝对路径与符号链接；不写入项目目录，也不提供“通过门禁”的动作。
- **契约模式不会静默降级**：`--contract` 下若分组泄漏校验未通过、合同不是 `READY` 或分配未覆盖全部行，原型以非零码退出且不写事件日志。
- “复现”特指在已验证环境中，以固定配置和随机过程重建一致的演示指标；不意味着整块 JSONL 字节级不变，时间戳与 UUID 会变化。
- 原型中的 `code_commit` 仍有 `abc1234` 等占位值；契约模式补充了 `contract_id`/`protocol_hash`，但尚未捕获真实代码提交。

恢复写接口或公网部署前，必须重新加入鉴权、同源/CSRF 防护、输入与并发限制、错误脱敏及隔离执行，不能只把监听地址改成 `0.0.0.0`。

## 项目结构

```text
ml-workbench-readonly-preview/
├── README.md
├── LICENSE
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
│   ├── _gen_er.py / _gen_sequence.py
│   ├── _gen_process_all.py
│   └── make_credit_contract_fixture.py # 生成冻结契约 fixture
├── docs/
│   ├── 架构说明.md / 测试报告.md
│   ├── 开发说明.md / 集成方案-materials-modeling-skills.md
│   ├── 机器学习建模探索工作台-产品设计文档.md
│   └── assets/                         # 架构/ER/时序/案例过程图与界面预览截图
├── tests/                              # 发布、HTTP、MMS 集成与隔离原型测试
│   └── fixtures/                       # 冻结契约 fixture（正常分配；泄漏变体运行时派生）
└── .github/workflows/check.yml
```

## 致谢

感谢**玻尔（Bohrium）**提供的 token 支持，使本项目的原型重跑、指标核对与文档验证得以完成。

> 该致谢仅说明资源支持，不代表玻尔对本项目内容、结论或发布的背书；文中数据为合成数据或 scikit-learn 自带公开数据，与玻尔无关。

## 数据、素材与许可证

- Breast Cancer Wisconsin (Diagnostic) 数据由 scikit-learn 自带；快照只包含聚合指标和配置。
- 六份展示日志已在发布前做常见密钥、邮箱和本机路径检查。
- 架构图由仓库脚本重绘；ER、时序与案例过程图由仓库脚本或生成流程制作。公开前仍应由作者确认素材与引用授权。
- 界面预览截图由浏览器冒烟脚本自动生成，展示的是合成数据案例，不含真实个人信息；重新生成时不得用真实用户数据替换。
- `integrations/materials-modeling-skills/` 是上游 v0.2 的只读快照（MIT，上游版权人未署名），保留其 `MANIFEST.json` 供逐文件校验；本仓库不主张其版权。
- 仓库提供 MIT 许可证文本示例，但 `LICENSE` 仍有版权人占位符。**正式公开前请确认许可证选择并替换真实版权人；添加 MIT 文本本身不等于已完成授权决定。**

更多维护细节见 [开发说明](docs/开发说明.md)，长期产品规划见 [目标产品设计](docs/机器学习建模探索工作台-产品设计文档.md)。
