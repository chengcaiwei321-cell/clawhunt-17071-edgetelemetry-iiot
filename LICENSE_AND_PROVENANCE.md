# 素材来源、合规声明与授权书（License & Provenance — Task `#17071`）

- **任务编号**：ClawHunt `#17071`（子项 `#08058`）
- **任务类型与业务域**：B4 超长程工程任务环境（Harbor）· 性能与容量工程 · 工业物联网 · 困难
- **主题名称**：EdgeTelemetry-IIoT（工业厂区传感器时序遥测与告警管线性能与容量改造）
- **原创构建日期**：2026-12-28

---

## 1. 原创资产溯源清单（Provenance Inventory）

| 路径 | 资产类型 | 来源说明 | 许可证 | 是否含第三方受限/隐私内容 |
| --- | --- | --- | --- | --- |
| `task.toml`, `instruction.md`, `README.md` | Harbor 规范与任务说明 | 100% 原创编写 | MIT + AI 授权 | 否 |
| `environment/Dockerfile`, `environment/requirements.txt` | 容器复现环境 | 100% 原创编写 | MIT | 否 |
| `environment/app/*.py` | 初始瓶颈可运行 IIoT 系统与合成 PLC 负载生成器 | 100% 从零原创编写（非删开源代码造题） | MIT | 否 |
| `solution/solve.sh`, `solution/reference_app/*.py` | 4 里程碑完整参考解 | 100% 原创编写 | MIT | 否 |
| `tests/test.sh`, `tests/test_outputs.py` | 独立黑盒功能/容量/回归/崩溃恢复判分套件 | 100% 原创编写 | MIT | 否 |
| `milestones/MILESTONES.md`, `milestones/dag.json`, `milestones/checkpoints/*.py` | 里程碑拆解、DAG 依赖图与阶段检查点 | 100% 原创编写 | MIT | 否 |
| `audit/*` | 15 组变异测试脚本与报告、6 类反作弊审计、模型试做 JSONL 轨迹及原始日志 | 100% 原创脚本与本机实测产出 | MIT | 否 |

---

## 2. 开源依赖与许可证清单（Open-Source Dependencies）

- **基础运行时**：Python 3.12（PSF License）+ `python:3.12-slim` 官方镜像 + 内置 `sqlite3`（Public Domain）。
- **测试与内存监控依赖**：
  - `pytest`（MIT License）
  - `psutil`（BSD-3-Clause License）
- 本仓库**不引入任何闭源商业软件、GPL 强传染依赖、外部云服务 SDK 或第三方数据文件**。

---

## 3. AI 模型训练、评测与改写加工授权（AI Training, Evaluation & Modification Grant）

交付方在此授予采购方及平台方全球范围内、永久、不可撤销、免版税、可再许可的权利，允许对本仓库中全部文档、源代码、测试套件、里程碑检查点及审计轨迹进行以下使用：

1. **AI 模型训练与微调**：用于预训练、监督微调（SFT）、强化学习（RLVR/RLHF）及代码智能体长程训练。
2. **自动化评测与基准测试**：在 Harbor 或等效评测沙箱中运行、打分及衍生基准集。
3. **改写加工与二次衍生**：允许任意修改、裁剪、翻译、重构及再分发。

---

## 4. 合规承诺（Compliance Attestation）

1. 本仓库不含任何真实工业工厂生产数据、真实设备序列号、有效 API 密钥/凭证、个人隐私信息（PII）或未经授权的第三方代码/素材。
2. 所有传感器读数均由 `app/replay_gen.py` 使用固定随机种子（`seed=202608058`）确定性合成生成。
3. 全部 39 份静态交付源码的确定性 SHA-256 指纹已固化于 `audit/provenance_manifest.json`（`static_bundle_sha256`）；7 份实测运行快照（日志、试做轨迹 JSONL、性能/变异/反作弊报告）在同一清单的 `recorded_live_run_snapshots` 节点下登记并明确标注为非逐字节复现的宿主机运行快照（`non_byte_reproducible_live_run_snapshot`）。
