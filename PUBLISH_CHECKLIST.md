# 发布清单（只读回放版）

> 适用范围：`v0.1.0-readonly-preview`（独立 Web 回放 + 门禁视图 + Host-only 插件）。
> 勾选状态记录的是**实际执行过**的动作；未公开（仓库仍为 private）的项目保持未勾选。

- [x] 确认发布范围是“只读回放版”，不把完整交互版的审查结论混用过来。
- [x] 许可证采用 MIT，版权人已填 `YueQiandesedianzi`（见 `LICENSE`）。
- [x] 仓库定名为 `ml-workbench-readonly-preview`，README 标题、介绍与本清单一致。
- [x] 核实图片与生成资产来源：架构图 / ER / 时序 / 案例过程图 / 契约对照图均由 `scripts/` 重绘；三张界面截图由 `scripts/_check_ui.mjs` 复现；上游 `integrations/` 快照保留其自身 LICENSE 与 MANIFEST。
- [ ] 在全新目录克隆，安装依赖，并运行 `python tests/test_release.py -v --run-prototypes`（本地做过一次克隆校验：vendor 哈希与六份 JSONL 一致、`unittest` 通过；尚未在全新机器上跑完整 `--run-prototypes`）。
- [x] 执行 `git diff --cached --check`、`git status --short`，确认没有个人会话、日志或缓存（`__pycache__`、`frontend/sessions` 均在 `.gitignore` 中，工作树 clean）。
- [ ] 为仓库启用可用的 Secret Scanning / Push Protection（私有仓库需相应套餐；Actions 已启用并跑 `check.yml`）。
- [x] 先创建空仓库、再由本地首次提交推送，未把原工作区历史或其他项目带入。
- [ ] 首次**公开**后再访问六个案例与 README 图片链接，并确认发布标签（`v0.1.0-readonly-preview` 已创建，但仓库当前为 private）。

## 实际执行过的命令

```bash
git init -b main
git add .
git diff --cached --check
git commit -m "feat: 只读工作台集成 MMS 门禁契约（阶段 1 + 2）"
git remote add origin https://github.com/YueQiandesedianzi/ml-workbench-readonly-preview.git
git push -u origin main
```

> 只在已隔离的预览目录中执行这些命令；不要混有其他项目的原工作区根目录运行。
> 本机 `github.com:443` 不稳定时，可用 `api.github.com` 的 Git Data API 推送，但最终应让本地与远端 SHA 一致（见 `docs/测试报告.md` 第 10 节的做法说明）。
