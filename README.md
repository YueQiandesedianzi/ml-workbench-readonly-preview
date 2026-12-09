# 机器学习建模探索工作台

在网页完成 **数据预检 → 源码导入 → 冻结运行 → 轮次对比 → 复现导出**。从历史轮次只替换一个模块，在同一套划分下检验改动。算法源码用 Git 管理，每轮记录配置、提交、指标和证据。

[本地上手](#本地上手) · [公开 PU 任务](#公开-pu-任务) · [DeepSeek Harness](#deepseek-harness) · [数据和导出](#数据和导出) · [测试与开发](#测试与开发)

![模拟 PU 拉伸强度工作台的轮次流程树。左列固定建模步骤，各轮沿父子关系横向排列。](docs/assets/pu-workbench-preview.webp)

上图是模拟 PU 拉伸强度任务。从岭回归基线分支替换算法时，预处理、冻结划分和评价口径沿用父轮。单轮可隐藏，改动的模块会高亮。

## 本地上手

在仓库根目录执行。以下命令使用 CI 验证过的 Python 3.13 环境，需要 Git。示例数据由固定种子生成。

```sh
python -m pip install -r requirements.txt -c constraints-ci.txt
python -m workbench.synthetic_pu --output-dir projects/demo/acceptance
python frontend/server.py 8771 --preflight-report projects/demo/acceptance/preflight.json --stage2-state projects/demo/state
```

打开[模拟 PU 冻结预检](http://127.0.0.1:8771/preflight)。重复生成时使用新的输出目录，避免覆盖已有的报告。

### 用模拟数据完成两轮对比

模拟任务包含 60 个配方，每个配方重复测量 3 次，共 180 条记录。预检按配方分组，把同一配方的重复测量放在同一划分。页面会显示排除的标识列，以及一列逐行复制了目标值的后测字段。

1. 在预检页查看「模拟 PU 拉伸强度回归」的输入、排除列和逐折分布，再点「进入模块接入与运行」。
2. 在「导入源码」选择「回归算法」，点「下载模板」取得 `ridge.py`。上传该文件，模块名称填「岭回归」，点「保存草稿」。
3. 在「校验与收录」选择刚保存的草稿，使用默认参数，点「检查模板并试跑」。两项通过后点「确认收录并提交 Git」。修改源码或参数后，需要重新校验对应草稿。
4. 在「冻结任务运行」选择模拟任务和「岭回归」，沿用默认预处理，点「运行并记录结果」。完成后，在「运行结果」查看两种验证指标和源码提交。
5. 将下方代码保存为 `forest.py`，同样按「回归算法」上传、试跑和收录，模块名称填「随机森林」。
6. 从岭回归结果点「从此轮开分支」。替换位置选「算法」，替换模块选「随机森林」，然后点「创建分支并运行」。对比区会显示父子连线和高亮的算法改动。两轮使用相同的冻结协议、随机种子和预处理，可各自开启或关闭。

<details>
<summary>随机森林算法模板</summary>

```python
from sklearn.ensemble import RandomForestRegressor

MODULE_API_VERSION = 1


def build_estimator(*, params, seed):
    return RandomForestRegressor(
        n_estimators=params.get("n_estimators", 80),
        random_state=seed,
        n_jobs=1,
    )
```

</details>

网页接收 UTF-8 的单个 `.py` 文件，最大 64 KiB。算法构造函数返回待拟合的 scikit-learn 实例。分类和预处理各有对应模板，支持的构造器与参数以页面为准。试跑使用合成小样本，正式运行用 Pipeline 在每个训练折内拟合预处理。

## 公开 PU 任务

| 任务 | 目标 | 固定版本数据 |
| --- | --- | --- |
| TPU 玻璃化转变温度回归 | `Tg` | [DMA4.csv](https://github.com/LCL0216/Machine-Learning-Frameworks/blob/5494ca182edbd698f49d4df3ee126bf540956aaa/github/DMA4/DMA4.csv) |
| 硬质 PU 泡沫密度二分类 | `Density_Level` | [classification_gopujian.csv](https://github.com/big-material/RPUF/blob/4792998614625c6cd2b2f598547a15996bc049c6/01-predict/03-classification/EXCEL/classification_gopujian.csv) |
| 硬质 PU 泡沫四象限多分类 | `Quadrant` | 与二分类共用同一份 CSV |

将两份原始 CSV 放在 `projects/pu-input/`，并将[来源清单](docs/public-pu-source-manifest.json)保存为同目录的 `source-manifest.json`。预检会核对文件哈希，以相同模型输入分组重复样本，并检查分类各折的类别覆盖。

```sh
python -m workbench.public_pu_preflight --source-dir projects/pu-input --output-dir projects/pu/acceptance
python frontend/server.py 8770 --preflight-report projects/pu/acceptance/preflight.json
```

### 审核并启用冻结任务

打开[公开 PU 冻结预检](http://127.0.0.1:8770/preflight)，逐项核对来源与 SHA-256、特征和排除原因、重复输入分组及切分统计。分类任务还要核对训练、开发验证、封存测试与每个内折的类别覆盖。回归采用分组切分，分类采用分组分层切分。默认种子为 42，开发验证和封存测试的目标比例各为 20%，训练部分采用 5 折。由于按组切分，实际比例以报告为准。分类缺少必需类别时，预检会报错并停止冻结。

人工审核通过后，停止预检服务，再使用下列命令启动模块工作区。

```sh
python frontend/server.py 8770 --preflight-report projects/pu/acceptance/preflight.json --stage2-state projects/pu/state
```

首次启动会在状态目录内写入 `approved-preflight.json`，绑定当前报告的 SHA-256。点击任一任务的「进入模块接入与运行」，运行页会预选该任务。保留验收目录里的 `preflight.json`、同级 `projects/` 和配套状态目录，即可接着使用原协议。数据更新后，请为新报告创建新的验收目录与状态目录。

### PU 预聚体黏度

从[论文作者的固定版本仓库](https://github.com/joepugar/viscosity-modeling/tree/57ede2b22f964a99d6467d627236c37d0a7231d2)下载 `FeatureSpaces.xlsx` 和 `ViscTempData.xlsx`，放在 `workbooks/`。

```sh
python -m pip install openpyxl
python -m scripts.prepare_pu_viscosity --source-dir workbooks --output-csv projects/viscosity.csv --provenance projects/viscosity-provenance.json
python -m workbench.pu_viscosity run --csv projects/viscosity.csv --provenance projects/viscosity-provenance.json --projects-root projects --source-dir workbooks
```

运行 `python frontend/server.py 8769 --workbench-project <上一步输出的项目目录>` 后打开[黏度对比页](http://127.0.0.1:8769/viscosity)。可按配方对照实测与预测、残差及实测黏度分布，切换开发留出和训练折外结果，并下载含算法、划分和回放说明的复现 ZIP。

<details>
<summary>Andrade 分支诊断</summary>

第 4 轮用每个训练配方的五个登记点拟合 Andrade 参数，第 5 轮改用该折训练配方的完整原始曲线。两轮使用同样的三个理化描述符训练 GPR 预测 B，在同一划分下对照。

```text
python -m workbench.pu_viscosity extend --project <项目目录> --source-dir workbooks
python -m workbench.pu_viscosity diagnose-andrade --project <项目目录> --source-dir workbooks
```

诊断将第 4、5 轮折外平方误差变化按配方和温度配对，并对照曲线拟合与 B 预测。

</details>

## DeepSeek Harness

通过 DSH 插件管理安装 `@local/ml-workbench-readonly`。先在独立网页完成公开数据验收，再将 DSH 配置指向同一份报告和状态目录。

| 配置项 | 对应内容 |
| --- | --- |
| `workbenchRoot` | 本仓库根目录。从仓库原位加载插件时可以自动探测，单独安装插件副本时应明确设置 |
| `pythonPath` | 已安装工作台依赖的 Python 解释器 |
| `projectsRoot` | 验收目录中的任务项目集合，例如 `projects/pu/acceptance/projects` |
| `preflightReport` | 冻结报告，例如 `projects/pu/acceptance/preflight.json` |
| `stage2State` | 含 `approved-preflight.json` 的状态目录，例如 `projects/pu/state` |
| `enableModuleActions` | 需要导入、收录和运行时设为 `true`，并通过本机所有者会话操作 |

| DSH 路径 | 当前功能 |
| --- | --- |
| `/_dsh/ml-workbench/preflight` | 三项公开 PU 预检、同页明细和任务预选 |
| `/_dsh/ml-workbench/modules` | 源码预览、检查、试跑、收录与冻结运行 |
| `/_dsh/ml-workbench/stage2` | 查看已保存的折外和开发验证结果 |

完整的横向流程树与黏度复现包在独立网页端打开。插件安装与路径配置见 [DSH 集成说明](plugins/deepseek-workbench/README.md)。

预检页缺少运行入口时，先核对报告是否通过验收、状态目录是否配套，再检查当前会话与 `enableModuleActions`。宿主启动后可运行下面的检查，端口按实际配置替换。

```sh
python scripts/_check_dsh_host.py --require --url http://127.0.0.1:8781
```

## 数据和导出

- 网页服务监听本机回环地址。源码、状态、模型和运行数据保存在本地。建议把工作数据放在 Git 已忽略的 `projects/` 或 `workbooks/`。
- 模型包里的示例 CSV 由特征类型生成。模型文件和逐行预测可能包含训练衍生信息，分享前按项目的数据使用范围核对。
- PU 论文原始数据向作者仓库获取，按来源条款使用。本仓库保留来源、版本和 SHA-256。

### 结果与证据

| 内容 | 如何解读或定位 |
| --- | --- |
| 折外验证（OOF） | 每个训练样本的预测来自未用它拟合的模型。比较同一冻结协议下的轮次时，可同时看逐折均值和合并折外指标 |
| 开发验证 | 在训练部分重新拟合后，对单独的开发集评分，检查折外表现能否延续 |
| 运行产物 | 任务项目的 `runs/<运行ID>/` 中包含 `run_summary.json`、`metrics.json`、`fold_metrics.csv`、`predictions.csv` 等 |
| 模块和轮次 | 状态目录的 `modules/modules.git` 保存源码，状态目录的 `runs/` 保存网页使用的轮次索引 |
| 封存测试 | 预检显示分配统计，模型指标留给最终评估 |

公开 PU 回归的主指标为 RMSE，越低越好。分类为平衡准确率，越高越好。对比模块替换的效果时，核对两轮使用相同的数据版本、冻结协议和评分口径。

### 导出回归模型与报告

从预检报告的 `artifacts.project` 找到相对于验收报告的项目目录，并用网页记录里的运行与协议编号替换下列占位值。

```sh
python -m workbench model.export --project PROJECT --run RUN_ID --out projects/export-model
python -m workbench model.predict --package projects/export-model --csv projects/export-model/example_input.csv
python -m workbench report.build --project PROJECT --protocol PROTOCOL_ID --out projects/report.html
```

模型包包含模型、特征定义、合成示例 CSV、预测脚本和哈希清单。上例用合成输入检查数值型回归输出，正式预测时按特征清单提供数据。黏度网页的复现 ZIP 还附有该案例的算法、划分记录和回放命令。

## 测试与开发

```sh
python -m unittest discover -s tests -v
python tests/test_release.py -v --run-prototypes
node --test tests/test_dsh_preflight_data.mjs
```

隔离测试会在临时目录重跑原型。系统图、门禁和制图步骤见[架构说明](docs/架构说明.md)、[开发说明](docs/开发说明.md)、[MMS 集成](docs/集成方案-materials-modeling-skills.md)及[测试报告](docs/测试报告.md)。

<details>
<summary>单独检查冻结划分、模块收录、轮次分支和界面</summary>

```sh
python -m unittest tests.test_stage1_frozen_classification tests.test_module_registry tests.test_stage3_branch -v
python scripts/_gen_architecture.py --check
```

界面检查需要 Chrome 和 Node.js（CI 使用 24）。先在一个终端启动带测试夹具的服务，再在另一个终端运行检查。

```sh
python frontend/server.py 8766 --project tests/fixtures/mms_credit
node scripts/_check_ui.mjs --url http://127.0.0.1:8766 --require-gate
```

</details>

<details>
<summary>维护入口和旧版验证快照</summary>

| 目录 | 内容 |
| --- | --- |
| `workbench/` | 数据、冻结协议、模块登记、运行和复现导出 |
| `frontend/` | 独立网页的预检、模块工作区、轮次树与黏度分析 |
| `plugins/deepseek-workbench/` | DSH 适配及其 Host 路由 |
| `integrations/` | MMS 契约、门禁和冻结验证集成 |
| `scripts/`、`tests/` | 数据准备、验证、制图和回归测试 |

`python frontend/server.py --dump` 可检查六份旧版验证快照的完整性。需要查看历史回放或 MMS 门禁时，可运行 `python frontend/server.py --project tests/fixtures/mms_credit`，打开 [MMS 门禁](http://127.0.0.1:8000/#project)。旧版快照记录聚合结果与配置。

</details>

项目代码采用 [MIT 许可证](LICENSE)。感谢玻尔（Bohrium）提供 Token 支持。
