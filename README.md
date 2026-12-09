# 机器学习建模探索工作台

在网页完成 **数据预检 → 源码导入 → 冻结运行 → 轮次对比 → 复现导出**。从历史轮次只替换一个模块，在同一套划分下检验改动。算法源码用 Git 管理，每轮记录配置、提交、指标和证据。

[本地上手](#本地上手) · [公开 PU 任务](#公开-pu-任务) · [DeepSeek Harness](#deepseek-harness) · [测试与开发](#测试与开发)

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

| 在工作台做什么 | 可以看到什么 |
| --- | --- |
| 在**冻结预检**看摘要，点选泄漏或类别覆盖明细 | 本任务的输入、排除列、重复分组、样本分配和内折覆盖 |
| 在**模块接入与运行**下载稳定模板，并预览上传的 Python 源码 | 模板检查和合成小样本试跑。确认收录后自动提交到本地模块 Git |
| 选择已收录的算法和可选预处理，运行当前冻结任务 | 折外与开发验证结果，以及对应的配置和源码提交 |
| 在**轮次对比**从历史轮次开分支，替换算法或预处理 | 固定步骤、父子关系、模块改动和并排指标。各轮可以单独开启或关闭 |

网页模板支持界面列出的 scikit-learn 构造器和参数。运行时用 Pipeline 在每个训练折内拟合预处理，封存测试集留待最终评估。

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

打开[公开 PU 冻结预检](http://127.0.0.1:8770/preflight)检查三个任务。验收当前报告后，停止服务并追加 `--stage2-state projects/pu/state` 重启。预检页的「进入模块接入与运行」会选中对应任务。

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

通过 DSH 插件管理安装 `@local/ml-workbench-readonly`。将 `projectsRoot` 指向验收目录里的 `projects`，并配置对应的冻结报告和 `stage2State`。需要导入和运行时，在本机所有者会话启用 `enableModuleActions`。

| DSH 路径 | 当前功能 |
| --- | --- |
| `/_dsh/ml-workbench/preflight` | 三项公开 PU 预检、同页明细和任务预选 |
| `/_dsh/ml-workbench/modules` | 源码预览、检查、试跑、收录与冻结运行 |
| `/_dsh/ml-workbench/stage2` | 查看已保存的折外和开发验证结果 |

完整的横向流程树与黏度复现包在独立网页端打开。插件安装与路径配置见 [DSH 集成说明](plugins/deepseek-workbench/README.md)。

## 数据和导出

- 网页服务监听本机回环地址。源码、状态、模型和运行数据保存在本地。建议把工作数据放在 Git 已忽略的 `projects/` 或 `workbooks/`。
- 模型包里的示例 CSV 由特征类型生成。模型文件和逐行预测可能包含训练衍生信息，分享前按项目的数据使用范围核对。
- PU 论文原始数据向作者仓库获取，按来源条款使用。本仓库保留来源、版本和 SHA-256。

## 测试与开发

```sh
python -m unittest discover -s tests -v
python tests/test_release.py -v --run-prototypes
node --test tests/test_dsh_preflight_data.mjs
```

隔离测试会在临时目录重跑原型。系统图、门禁和制图步骤见[架构说明](docs/架构说明.md)、[开发说明](docs/开发说明.md)、[MMS 集成](docs/集成方案-materials-modeling-skills.md)及[测试报告](docs/测试报告.md)。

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
