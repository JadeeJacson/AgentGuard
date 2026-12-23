# ADR 0019　v0.2 研究预览的版本边界

2026-12-21 · 采纳

冻结 [7892cc8](https://github.com/JadeeJacson/AgentGuard/tree/7892cc88a66de8e929f75a03e89d2af2110bdc4e)。发行包和 agentguard.__version__ 均为 0.1.0。早期材料中的 v0.1.2 表示基础复审里程碑。v0.2 是研究预览，尚未发包。发布前再统一更新两处包版本并建立新核心指纹。

保留 agentguard、ManagedRuntimeV2、evals/next 和旧判分。旧 C2 默认仍能复现。新增宿主放在 guard_runtime/task，评测放在 evals/v02。新目录独立记录源码、题集和结果，避免改写旧锁。 [第二批结果](../research/live-20261220/README.md) 支持将 C4 用作新宿主候选，挑战集未显示其优于 TEA。

旧题仅作回归，尤其是已查看的 R1.1 holdout。新增题单独编号。离线脚本不参与真实模型排名，不据此开放自动写入。单人实验仍只保留设计。验收时分别运行 scripts/check.py 与历史归档核验。
