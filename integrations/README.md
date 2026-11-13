# integrations：外部技能套件快照

本目录存放**只读的第三方快照**，用于让工作台读取外部契约与校验脚本。当前内容：

| 目录 | 来源 | 版本 | 许可证 |
| --- | --- | --- | --- |
| `materials-modeling-skills/` | <https://github.com/YueQiandesedianzi/materials-modeling-skills> | v0.2（`materials-modeling-skills-v0.2.zip`） | MIT（版权人未署名） |

## 维护规则

- **只读快照**：不要在此目录内直接修改上游文本。需要变更时先更新上游，再整体替换并重新校验哈希。
- **完整性**：上游自带 `MANIFEST.json`，记录 67 个文件的 sha256。校验方式：

  ```bash
  cd integrations/materials-modeling-skills
  python -c "import json,hashlib,pathlib;m=json.loads(pathlib.Path('MANIFEST.json').read_text(encoding='utf-8'));print(sum(1 for f in m['files'] if not pathlib.Path(f['path']).exists() or hashlib.sha256(pathlib.Path(f['path']).read_bytes()).hexdigest()!=f['sha256']))"
  ```

  输出 `0` 表示与上游快照逐文件一致。工作台侧的可选校验见 `tests/test_mms_vendor.py`。
- **不做子模块**：选择快照而非 submodule，是为了保持“离线可复现、无网络依赖”的既有定位；与上游同步必须是显式动作，而不是隐式漂移。
- **职责边界**：上游 `AGENTS.md` 是其政策源，拥有门禁、谱系、切分、claim 规则的解释权；工作台只负责读取与呈现，不复制成第二份规范。

## 拉取记录

- 拉取方式：`gh api repos/YueQiandesedianzi/materials-modeling-skills/contents/materials-modeling-skills-v0.2.zip` → base64 解码 → 解包。
- 复核时间：2026-11-13（Asia/Shanghai）。
- 复核结果：`MANIFEST.json` 声明的 67 个文件全部存在且 sha256 一致。

## 上游内容速览

- 12 个 skill（10 个核心流程 + 2 个领域扩展），分为 `.claude/skills/` 与 `.codex/skills/` 两棵完整副本；
- R0–R11 门禁与 `lean`/`submission` 两档模式定义在 `AGENTS.md`；
- 7 个 JSON Schema（`schemas/`）；
- 4 个纯标准库脚本（`scripts/`）：`init_workspace.py`、`validate_research_manifest.py`、`validate_model_execution_contract.py`、`check_group_leakage.py`；
- 2 个示例项目（`examples/dpu_literature`、`examples/teng_waveform`）。
