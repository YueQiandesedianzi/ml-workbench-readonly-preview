# 模拟发布转为真实发布前的最后确认

- [ ] 确认发布范围是“只读回放版”，不把完整交互版的审查结论混用过来。
- [ ] 决定是否采用 MIT；替换 LICENSE 中的 `[YOUR NAME OR ORGANIZATION]`。
- [ ] 把 `ml-exploration-workbench` 调整为最终仓库名，并检查 README 标题、介绍和徽章（如后续添加）。
- [ ] 核实所有图片、生成资产、数据集说明及引用。
- [ ] 在全新目录克隆，安装依赖，并运行 `python tests/test_release.py -v --run-prototypes`。
- [ ] 执行 `git diff --cached --check`、`git status --short` 和 `git diff --cached --stat`，确认没有个人会话、日志或备份。
- [ ] GitHub 仓库启用可用的 Secret Scanning / Push Protection 与 Actions。
- [ ] 创建一个**空的**GitHub 仓库，再由本地首次提交推送，避免把原工作区历史或其他项目带入。
- [ ] 首次公开后再访问六个案例和 README 图片链接，最后创建版本标签。

## 模拟命令（本次没有执行）

```bash
git init -b main
git add .
git diff --cached --check
git commit -m "Prepare read-only workbench preview"
git remote add origin https://github.com/<YOUR_ACCOUNT>/<YOUR_REPO>.git
git push -u origin main
```

> 不要在混有其他项目的原工作区根目录运行这些命令；请在这个已经隔离的预览目录中初始化。
