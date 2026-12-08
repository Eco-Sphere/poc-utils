C:\Users\31309\Documents\Default Project\poc-utils\test_power_monitor_950.py# power_monitor 多节点 NPU / BMC 监控

> 通过 **SSH** 采集 NPU（`npu-smi`）、CPU（`top`）指标，通过 **IPMI**（`ipmitool`）读取
> CPU 侧 / NPU 侧 BMC 整机功耗，逐节点输出 CSV 时序日志，用于压测性能分析。
> 适配 Ascend 950DT / A5 / Ascend 910 多节点集群。

## 用途

对多节点集群周期采样，得到每个节点的 AICore 利用率、单卡功耗、HBM 占用、vLLM 进程 CPU、
系统 CPU 以及整机（CPU/NPU 侧）功耗，输出 CSV 供 Excel / pandas 绘图表分析。

## 功能特性

- 并发多节点采集，每轮统一时间戳，便于多节点时序对齐
- 每节点独立 CSV 日志，采集失败原因写入 `error` 列C:\Users\31309\Documents\Default Project\poc-utils\test_power_monitor_950.py
- 自动尝试多套 IPMI cipher 组合，尽量兼容不同 BMC
- Ctrl+C 优雅退出

## 前置依赖
C:\Users\31309\Documents\Default Project\poc-utils\test_power_monitor_950.py
| 依赖 | 安装 |
| --- | --- |
| `ipmitool`（读取 BMC 功耗） | `yum install ipmitool -y` 或 `apt install ipmitool -y` |
| `paramiko`（SSH） | `pip3 install paramiko` |

## 部署

### 1. 获取代码

```bash
git clone https://github.com/Eco-Sphere/poc-utils.git
cd poc-utils
```

### 2. 修改节点清单

编辑 `power_monitor_950.py` 中的 `NODES`，填入各节点 IP / 账号。
每条记录 10 个字段（密码字段无需填写，运行时从环境变量读取）：

| 字段 | 说明 |
| --- | --- |
| `role` | `P` 主节点 / `D` 数据节点，可自行标记 |
| `os_ip` / `os_user` | 节点操作系统 SSH 的 IP / 账号 |
| `os_pwd` | SSH 密码（环境变量 `POWERMON_OS_<IP>`） |
| `cpu_bmc_ip` / `cpu_bmc_user` | CPU 侧 BMC 的 IP / 账号；无则填 `None` 跳过 |
| `cpu_bmc_pwd` | CPU BMC 密码（环境变量 `POWERMON_CPU_BMC_<IP>`） |
| `npu_bmc_ip` / `npu_bmc_user` | NPU 侧 BMC 的 IP / 账号；无则填 `None` 跳过 |
| `npu_bmc_pwd` | NPU BMC 密码（环境变量 `POWERMON_NPU_BMC_<IP>`） |

### 3. 注入密码（环境变量）

密码一律通过环境变量传入，**严禁写死在脚本里**。命名规则：
`POWERMON_<类别>_<IP>`，其中 IP 的 `.` 换成 `_`，类别为 `OS` / `CPU_BMC` / `NPU_BMC`。

```bash
export POWERMON_OS_141_61_54_220='你的SSH密码'
export POWERMON_CPU_BMC_141_61_54_217='你的CPU_BMC密码'
export POWERMON_NPU_BMC_141_61_54_193='你的NPU_BMC密码'
# ... 其余节点依此类推
```

> 任一节点密码缺失，脚本启动即报错退出并提示缺失的变量名。

## 使用

```bash
python3 power_monitor_950.py
```

脚本内可调参数：

- `MODEL` / `TESTCASE`：用于日志目录命名
- `INTERVAL`：采集间隔（秒），不建议设置小于 5 秒，过高频率会打满 BMC / SSH

停止：控制台按 `Ctrl+C`，脚本完成本轮写入后优雅退出。

## 日志输出

```
monitor_<MODEL>_<TESTCASE>_<时间戳>/
├── node_141.61.54.220_P.csv
├── node_141.61.54.216_P.csv
└── ...
```

CSV 列：`timestamp, node_ip, role, avg_aicore, avg_npu_power, avg_hbm_percent,
vllm_cpu, total_cpu, cpu_bmc_power, npu_bmc_power, error`

## 常见问题

- **BMC 读取为 None**：检查 BMC IP / 密码是否正确、网络是否通，脚本已自动尝试多套 cipher。
- **npu-smi 报错**：确认远端已装 CANN，且 `npu-smi info` 能单独执行成功。
- **采集超时**：调大 `INTERVAL`，避免高频轮询被 BMC 限流。

## 安全说明

- 密码**仅**通过环境变量注入，不落源码、不入 git、不写磁盘。
- 仅适用于内网可信集群；生产建议改用 SSH 私钥认证与专用低权限账号。