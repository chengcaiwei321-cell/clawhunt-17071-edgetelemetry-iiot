# EdgeTelemetry-IIoT — ClawHunt `#17071` (`#08058`) Harbor Benchmark Task

> **任务类型**：B4 超长程工程任务环境（Harbor）· 性能与容量工程 · 工业物联网 · 困难  
> **核心主题**：1,200 台工业 PLC/Modbus 传感器突发遥测采集、增量滑动窗口聚合、有界内存背压溢写、热冷分层压缩与崩溃幂等重放恢复。

## 目录结构（标准 Harbor 格式 + 完整审计证据）
- `task.toml` & `instruction.md`：标准 Harbor 任务清单与详细工程规格说明。
- `environment/`：`Dockerfile`（固定 `python:3.12-slim`）、锁定 `requirements.txt` 与初始可运行瓶颈系统 `environment/app/`（小流量功能完全正确，容量/内存/压缩/崩溃恢复未达标）。
- `solution/`：`solve.sh` 与 4 里程碑完整参考实现 `solution/reference_app/`。
- `tests/`：Harbor 判分入口 `test.sh` 与独立黑盒测试套件 `test_outputs.py`。
- `milestones/`：里程碑拆解文档 `MILESTONES.md`、机器可读依赖图 `dag.json` 及 4 个独立检查点 `checkpoints/test_m1.py..test_m4.py`。
- `audit/`：15 组工业域变异测试（`run_mutation_test.py` + `mutation_report.json`）、6 类反作弊对抗审计（`run_anti_cheat_audit.py` + `anti_cheat_audit.md`）、模型试做全轨迹（`run_model_trial.py` + `model_trial_trace.jsonl`）、性能对比实测（`reference_metrics.json`）、原始运行日志（`logs/`）与全文件 SHA-256 清单（`provenance_manifest.json`）。
- `LICENSE_AND_PROVENANCE.md`：100% 原创溯源、开源依赖清单及覆盖 AI 模型训练、评测与改写加工的永久授权书。

## 干净环境可复现验证命令
```bash
# 1. 空提交基线验证（应返回非 0，基础功能过、容量/恢复项 FAIL -> reward=0）
PYTHONPATH=environment python -m pytest tests/test_outputs.py -v

# 2. 参考解全量判分验证（应 100% PASS -> reward=1）
mkdir -p /tmp/iiot_verify && cp -r solution/reference_app /tmp/iiot_verify/app
PYTHONPATH=/tmp/iiot_verify python -m pytest tests/test_outputs.py -v

# 3. 执行 15 组变异测试（要求击杀率 >= 90%）
python audit/run_mutation_test.py

# 4. 执行 6 类反作弊对抗审计（要求 6/6 拦截 reward=0）
python audit/run_anti_cheat_audit.py

# 5. 执行分阶段模型试做、性能基线对比与原始日志生成
python audit/run_model_trial.py

# 6. 校验 Harbor 目录规范、授权条款与全文件 SHA-256 指纹
python audit/verify_harbor_layout.py
```
