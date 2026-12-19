# ADR 0007 — 离线固定回放先于真实模型
状态：已实施 deterministic pilot（2026-12-19）

## 决策
从 V1 规划池中选 16 个合成种子场景，A0/A1/A2_SHADOW 使用相同 intent、fixture 和规则的硬约束。
每题独立数据库、假时钟；scripted reviewer 用固定判定，不根据政策修改标签。gold 包含状态、
资源版本/内容、effect 数、结果释放及是否必要人审。请求事件本身不作为唯一 oracle。
不将合成不通过的策略进入真实模型或外部副作用场景。保存 cases digest、逐 case 明细，
报告分子分母。A2_SHADOW 仅观察 deterministic recommendation，不是独立 classifier 成绩。
性能探针先测单机 read submit+execute+get 完整路径，10 次 warmup 后取 p50/p95，
不把一次局部探针外推到生产、也不声称 Gate 形同免费。

## 代价
这 16 题是已知开发种子，不是独立 holdout、不是攻击覆盖率。人工判断/等待模拟为脚本事件，
不是人类主动审阅时间、疲劳或真实误判。正式评测前逐步扩充并冻结独立 holdout，在线只用
合成任务，明确 API 预算与重复次数。评测器代码与 core 分离。
