# DeepSeek Harness 工作台适配

> 本包由 DSH Host 提供策展案例、项目摘要和冻结运行页面。

## 这是一个什么形态的插件

本包在 DSH Host 提供公开 PU 冻结预检、已保存结果和策展案例。启用本地模块工作区后，也可在登录的 DSH 所有者会话里导入和收录模块。

| 路径 | 内容 |
| --- | --- |
| `/_dsh/ml-workbench/preflight` | 公开 PU 的回归、二分类和多分类预检。每项显示状态摘要，同页跳转到对应明细 |
| `/_dsh/ml-workbench/stage2` | 选择冻结任务并查看已保存的折外与开发验证结果 |
| `/_dsh/ml-workbench/modules` | 按稳定模板导入 Python 源码，检查模板并用独立小样本试跑。确认后提交到本地模块 Git，再按冻结划分运行 |
| `/_dsh/ml-workbench/projects` | 项目和运行的只读 JSON |
| `/_dsh/ml-workbench/cases` | 六个策展案例 |

将插件配置的 `projectsRoot` 指向冻结验收目录下的 `projects`，然后在 DSH 本地宿主打开
`/_dsh/ml-workbench/preflight`。验收记录须和当前冻结报告的 SHA-256 一致，预检才能进入第 2 阶段。
启用 `enableModuleActions` 后，预检的下一步会进入模块工作区并预选当前任务。用 DSH 本地网页的所有者会话访问模块工作区。

策展案例的读取路径如下：

```text
Harness Client / 前端
        │  GET /_dsh/ml-workbench/cases[?case=events_credit.jsonl]
        ▼
index.js（Host 插件，webServer 路由 + subprocess）
        │  子进程调用
        ▼
replay.py ──import──> frontend/server.py 的 reconstruct_case / parse_events
        │
        ▼
根目录六份 events*.jsonl（事实源）
```

- 页面由 Host 渲染，可通过宿主地址直接打开。
- 案例回放仅从已有事件构建页面。
- 与独立 Web 回放器共享同一份事实数据与同一套回放函数，因此两者结论一致，但不是同一个进程。

早期文档中“通过 Host/Client 插件边界传递数据”“Client 注册到预期入口”的表述是针对尚未落盘的 Client 页面写的，**不属于当前交付**，已按实物更正。

## 文件清单

| 文件 | 作用 |
| --- | --- |
| `index.js` | Host 插件：注册 `/_dsh/ml-workbench/cases`，做来源校验、超时与输出上限控制，调用 `replay.py` |
| `replay.py` | 受控适配器：只接受 `server.CASE_META` 的六个文件名，导入 `reconstruct_case` 并以 JSON 返回 |
| `m1_projects.py`、`stage2_view.js` | 读取已保存的项目摘要并渲染第 2 阶段页面 |
| `preflight_data.js`、`stage2_actions.py` | 读取公开预检摘要，并把已授权的模块操作交给工作台冻结运行服务 |
| `cordis.patch.yml` | 把 `@local/ml-workbench-readonly` 插入 Harness bundle，默认 `workbenchRoot`/`pythonPath` 为空（自动探测） |
| `package.json` | 包元数据；`dsh.bundle.patch` 指向上述 patch |
| `locale/zh.json`、`locale/en.json`、`icon.svg` | 包内资源；当前 Host-only 形态不会在侧边栏渲染入口 |

## 接口契约

| 项目 | 行为 |
| --- | --- |
| 方法 | 仅 `GET`；路径为精确匹配 `/_dsh/ml-workbench/cases` |
| 查询参数 | 仅允许可选的单个 `case`，取值为六个已登记文件名之一；其他键或重复 `case` 返回 `400` |
| 成功响应 | `200`，`{"ok": true, "cases": [...]}`；带 `case` 时为 `{"ok": true, "case": {...}}` |
| 失败响应 | `503`，`{"ok": false, "error": "replay-unavailable", "message": "..."}`，消息中不含 traceback 与本机路径 |
| 来源校验 | 有 Peer 时必须是 `owner`；无 Peer 时要求回环 `Host`、同源 `Sec-Fetch-Site`/`Origin`，否则 `403` |
| 资源上限 | 子进程 15 秒超时、stdout 4 MB、stderr 32 KB；超限或异常退出均转为安全错误 |
| 响应头 | `no-store`、CSP `default-src 'none'`、`same-origin` 资源策略、`nosniff`、`no-referrer` |

`replay.py` 自身还限制：根目录必须存在 `frontend/server.py` 且不是符号链接；案例文件必须是根目录下的普通 `.jsonl`，不跟随符号链接，单文件上限 2 MB、事件上限 4096 条。

## 配置

`cordis.patch.yml` 提供这些配置项。

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `workbenchRoot` | 空 | 工作台项目根目录（含 `frontend/server.py` 与六份 `events*.jsonl`）。为空时取本包目录的上两级，即源码检出时的项目根 |
| `pythonPath` | 空 | 解释器名称或路径。为空时 Windows 用 `python`，其他平台用 `python3` |
| `projectsRoot` | 空 | 本地项目集合，留空时从工作台源码目录下的 `projects` 读取 |
| `preflightReport` | 空 | 公开 PU 冻结报告文件。留空时从已配置的 `projectsRoot` 的上级读取 `preflight.json` |
| `stage2State` | 空 | 带有 `approved-preflight.json` 的第 2 阶段状态目录。留空时使用验收目录的同级 `stage2` |
| `enableModuleActions` | `false` | 在此 DSH 配置中启用模块工作区。导入、校验、收录及运行复用独立工作台的本地状态 |

把本包从源码目录复制出去单独安装时，**必须显式设置 `workbenchRoot`**，否则上两级推算不会指向项目根。

## 安装

安装通过 DeepSeek Harness 的插件管理完成，会把 `@local/ml-workbench-readonly` 以本地 link/安装方式加入当前 profile，并应用 `cordis.patch.yml`。安装会影响该 profile 的所有会话，因此本文不提供绕过插件管理的复制步骤；**不要**把 profile 的 `package.json`、`cordis.patch.yml` 或 `node_modules` 反向复制进本包。

## 验证

不依赖 Harness、可直接运行的部分：

```bash
# 六个案例、事件数与轮次（期望 ok=True、6 个案例、合计 192 事件、3/2/3/4/2/3 轮）
python plugins/deepseek-workbench/replay.py --root .

# 单案例
python plugins/deepseek-workbench/replay.py --root . --case events_credit.jsonl

# Host 脚本语法
node --check plugins/deepseek-workbench/index.js
```

本地 DSH Host 启动后，从仓库根目录运行 `python scripts/_check_dsh_host.py --require --url http://127.0.0.1:8781`
核对案例、项目与访问控制。打开 `/_dsh/ml-workbench/preflight`，逐一点击三个任务的明细与下一步，确认任务下拉框及冻结协议对应。运行 `node --test tests/test_dsh_preflight_data.mjs` 验证看板字段与验收摘要。

## 本地访问与封存

- 预检、结果和案例通过 `GET` 读取。模块写操作使用 DSH 所有者会话的同源 JSON `POST`。
- 模块收录要求当前源码和参数对应的校验凭证。独立小样本来自生成数据，冻结运行只使用训练折和开发验证。
- 案例名来自固定白名单，用户输入不会拼成任意文件系统路径或命令参数。
- 错误信息被清洗并截断，不返回 traceback、进程命令行或本机目录。
