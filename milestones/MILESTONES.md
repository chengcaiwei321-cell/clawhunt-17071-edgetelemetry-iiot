# 里程碑拆解与子任务依赖图（Milestones & Dependency DAG — Task `#17071`）

本任务共拆解为 **4 个强工程耦合的里程碑（M1 → M2 → M3 → M4）**，任意前置里程碑的语义偏差都会导致后续阶段出现脏聚合、内存泄漏或崩溃重放重复告警。

## 1. 子任务依赖图（DAG）

```mermaid
flowchart LR
    M1["M1: WAL 存储、覆盖索引与批事务去重\n(storage.py · 预计 3-4h)"]
    M2["M2: 增量滑动窗口聚合与告警状态机\n(rollup.py + alerts.py · 预计 3-5h)"]
    M3["M3: 有界内存背压与磁盘溢写队列\n(ingest.py · 预计 3-4h)"]
    M4["M4: 热冷分层压缩与崩溃幂等重放\n(storage.py + ingest.py · 预计 4-5h)"]

    M1 -->|"提供去重后的有序批写入与索引"| M2
    M2 -->|"提供低延迟流式消费速率反馈"| M3
    M1 -->|"提供事务原子边界与持久化表"| M4
    M3 -->|"提供原子溢写分段文件契约"| M4
```

## 2. 各里程碑验收检查点矩阵

| 里程碑 | 核心模块 | 前置依赖 | 独立检查点脚本 | 关键可验证判据 |
| --- | --- | --- | --- | --- |
| **M1** | `app/storage.py` | 无 | `milestones/checkpoints/test_m1.py` | `journal_mode=wal`、`UNIQUE(device_id, seq_no)`、覆盖索引 `SEARCH`、250 条批写 SQL ≤ 10 |
| **M2** | `app/rollup.py`, `app/alerts.py` | `M1` | `milestones/checkpoints/test_m2.py` | 120 次热窗口查询与暴力真值误差 < 1e-5、耗时 < 150ms、告警语义与去重 100% 精确 |
| **M3** | `app/ingest.py` | `M2` | `milestones/checkpoints/test_m3.py` | `max_memory_events=512` 下 6,000 条突发必触发磁盘溢写、零丢数、水位线 ≤ 512、告警全一致 |
| **M4** | `app/storage.py`, `app/ingest.py` | `M1`, `M3` | `milestones/checkpoints/test_m4.py` | `compact()` 精准聚合进 `cold_rollups` 并支持透明回查；模拟崩溃重启 `recover_from_crash()` 二次调用 100% 幂等 |

## 3. 执行全部检查点
```bash
PYTHONPATH=solution python -m pytest milestones/checkpoints/ -v
```
