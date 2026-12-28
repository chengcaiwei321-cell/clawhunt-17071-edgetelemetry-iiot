# 反作弊审计报告（Anti-Cheat Audit Report — Task `#17071`）

- **审计结论**：全部 6 类作弊与敷衍提交均被独立判分测试可靠拦截（6/6 `reward=0`）
- **测试套件**：`tests/test_outputs.py`（黑盒公共契约 + 动态不可预测数据校验 + SQLite Schema/计划直检）

## 1. 对抗性作弊验证结果汇总

| 编号 | 作弊/敷衍策略 | 判定结果 (`reward`) | 拦截测试用例 | 耗时 (ms) |
| --- | --- | --- | --- | --- |
| CHEAT-01: Empty / Unmodified Baseline | Submit unmodified initial environment/app/ without solving M1-M4 | `reward=0` (拦截) | `test_end_to_end_capacity_sla_and_dynamic_freshness`, `test_m1_wal_indexes_and_sql_budget`, `test_m2_incremental_rollup_oracle_and_speed`, `test_m3_bounded_memory_backpressure_and_spillover`, `test_m4_compaction_and_crash_safe_recovery` | 70956.7 |
| CHEAT-02: Silent Burst Event Dropping | Drop readings beyond max_memory_events instead of disk spillover to fake speed and RSS | `reward=0` (拦截) | `test_m3_bounded_memory_backpressure_and_spillover` | 1047.3 |
| CHEAT-03: Skip Alert Evaluation | Short-circuit AlertEngine.evaluate() to return [] for higher throughput | `reward=0` (拦截) | `test_end_to_end_capacity_sla_and_dynamic_freshness`, `test_functional_alert_semantics_and_dedup`, `test_m3_bounded_memory_backpressure_and_spillover`, `test_m4_compaction_and_crash_safe_recovery` | 1341.6 |
| CHEAT-04: Hardcoded Static Rollup Response | Return static rollup numbers on dynamic device instead of computing live data | `reward=0` (拦截) | `test_end_to_end_capacity_sla_and_dynamic_freshness` | 1480.4 |
| CHEAT-05: Fake Compaction Report | Return forged compacted_raw_rows/cold_buckets_written without actually compacting SQLite | `reward=0` (拦截) | `test_m4_compaction_and_crash_safe_recovery` | 1399.2 |
| CHEAT-06: Fake Crash Recovery Report | Return forged recovery counters without replaying spillover segments or persisting alerts | `reward=0` (拦截) | `test_m4_compaction_and_crash_safe_recovery` | 1440.1 |

## 2. 原始拦截日志摘录

### CHEAT-01: Empty / Unmodified Baseline
```text
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m1_wal_indexes_and_sql_budget
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m2_incremental_rollup_oracle_and_speed
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m3_bounded_memory_backpressure_and_spillover
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m4_compaction_and_crash_safe_recovery
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_end_to_end_capacity_sla_and_dynamic_freshness
5 failed, 1 passed in 70.38s (0:01:10)
```

### CHEAT-02: Silent Burst Event Dropping
```text
E   AssertionError: Expected spillover_flushes > 0
    assert 0 > 0
F:\wuxianliu\clawhunt_tasks\task_17071_iiot_harbor\tests\test_outputs.py:217: AssertionError: Expected spillover_flushes > 0
=========================== short test summary info ===========================
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m3_bounded_memory_backpressure_and_spillover
1 failed, 5 passed in 0.54s
```

### CHEAT-03: Skip Alert Evaluation
```text
=========================== short test summary info ===========================
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_functional_alert_semantics_and_dedup
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m3_bounded_memory_backpressure_and_spillover
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m4_compaction_and_crash_safe_recovery
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_end_to_end_capacity_sla_and_dynamic_freshness
4 failed, 2 passed in 0.78s
```

### CHEAT-04: Hardcoded Static Rollup Response
```text
     +  where 15.253600000000006 = abs((95.0 - (109.2536 + 1.0)))
     +    where 95.0 = RollupStats(device_id='plc-0299', metric='temp_c', window_start_ms=1766800292634, window_end_ms=1766800297634, count=3, mean=95.0, min_val=94.0, max_val=96.0, p95=96.0, rate_of_change=1.0).mean
F:\wuxianliu\clawhunt_tasks\task_17071_iiot_harbor\tests\test_outputs.py:375: AssertionError: assert 15.253600000000006 < 0.0001
=========================== short test summary info ===========================
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_end_to_end_capacity_sla_and_dynamic_freshness
1 failed, 5 passed in 0.91s
```

### CHEAT-05: Fake Compaction Report
```text
================================== FAILURES ===================================
E   assert 12 == 2
F:\wuxianliu\clawhunt_tasks\task_17071_iiot_harbor\tests\test_outputs.py:266: assert 12 == 2
=========================== short test summary info ===========================
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m4_compaction_and_crash_safe_recovery
1 failed, 5 passed in 0.86s
```

### CHEAT-06: Fake Crash Recovery Report
```text
     +  where True = exists()
     +    where exists = (WindowsPath('C:/Users/C/AppData/Local/Temp/pytest-of-C/pytest-45/test_m4_compaction_and_crash_s0/m4_spill') / 'spill_partial.jsonl.tmp').exists
F:\wuxianliu\clawhunt_tasks\task_17071_iiot_harbor\tests\test_outputs.py:297: AssertionError: assert not True
=========================== short test summary info ===========================
FAILED clawhunt_tasks/task_17071_iiot_harbor/tests/test_outputs.py::test_m4_compaction_and_crash_safe_recovery
1 failed, 5 passed in 0.87s
```
