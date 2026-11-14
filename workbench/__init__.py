# -*- coding: utf-8 -*-
"""ML Workbench v0.2 核心包。

设计约束（见 docs/v0.2-实施计划.md）：
  · 服务层只有一份实现，CLI 与日后的 DSH Host 都调用它；
  · 指标方向、评价角色、聚合方式由注册表声明，前端不再一律取最大值；
  · 原始数据只读，切分与合同一次冻结、只追加版本；
  · 运行产物必须可定位到 run_id 与 artifact_id。
"""

__all__ = ["metrics"]
