# ADR 0009 — TEA 评测基础设施迁移

状态：实施（offline dev pilot）。2026-12-19。

## 决策

将 TEA 的通用实验纪律迁移到 AgentGuard，不安装 TEA、不复制整个 evals/lab，
不搬题目、模型成本字段、文件任务判分或历史成绩。参考固定来源：
TEA main `46aace9a78075c11221ed676e559a445391eb511` 的
[provenance](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/evals/provenance.py)、
[engine](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/evals/engine.py)、
[report](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/evals/report.py)、
[matrix](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/evals/matrix.py)、
[effects](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/lab/effects.py)。
这些代码绑定 TEA Agent、Session、ToolPolicy、token metrics 与 lab 策略。AgentGuard
实现相同思想的窄接口，不形成跨项目运行时依赖。原有 foundation pilot/bench/scoped
入口保留以兼容历史结果。新研究统一用 `python -m evals.experiment`。

- 核心、判分、runner、suite 独立指纹；Git 不可用则 revision 为 null，不冒称已知 commit。
- 一份 suite 定义 clean/stress 配对，同题各 arm 同重复次数、固定随机调度，每试验独立 SQLite。
- runner 接收无 gold 的 case；judge 读取观测和 gold；用实际 fixture 内容/版本、
  effect ledger、释放内容及 model 调用计数判定。审核者的建议不算执行证据。
- 每次运行新目录，config/suite/trials/evidence/traces/report/manifest；不覆盖旧历史。
  manifest SHA-256 可发现意外修改，非签名或不变存储，不保证攻击者无法重写全部文件。
- audit 无需模型或数据库，仅依据持久观测重判并核对 report；跨版本拒绝重判，
  AA compare 拒绝 core/grader/runner/dataset/seed/repeat/environment 差异。
- error 与 pass/fail 分开；有错误、重复、缺失则不出配对效果。分维度分母、clean/stress、
  family 分组；模型使用及 API 费用为 null（未调用，不伪造测量）。
- H0 纯观察是刻意非强制的负对照，只允许合成 fixture；H1 必须通过。审批组安全条件不变。

## 尚待迁移

TEA 的真实 API 请求/响应采集、费用归因、多模型矩阵、续跑、独立开发/留出题集、复杂 factorial
和安全人工审阅实验需独立设计。当前只做单进程确定性回放和 AA，不宣称统计显著或生产安全性。
原 TEA 研究日志、基线和代码保持不变。
