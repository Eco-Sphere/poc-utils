# -*- coding: utf-8 -*-
"""power_monitor_950.py 开发者自测（单元测试）。

运行方式（在仓库根目录执行其一）：
    python -m unittest test_power_monitor_950 -v
    python test_power_monitor_950.py

设计说明：
- 仅依赖标准库 unittest + unittest.mock，无需额外测试依赖。
- paramiko 未安装时自动注入桩对象，保证 import 通过；SSH / IPMI 一律用 mock 验证。
- 纯函数（解析器、_get_password）做真值断言；含 IO 的函数（ssh_execute、
  _ipmitool_power、get_ipmi_power、query_node、Monitor）以 mock 隔离验证。
"""

import contextlib
import io
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

# ---------------------------------------------------------------------------
# 模块加载准备
# ---------------------------------------------------------------------------

REPO = os.path.dirname(os.path.abspath(__file__))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

# 未安装 paramiko 时注入桩，保证 `import paramiko` 成功（测试中再对具体方法打桩）
if "paramiko" not in sys.modules:
    _paramiko_stub = types.ModuleType("paramiko")
    _paramiko_stub.SSHClient = mock.MagicMock(name="SSHClient")
    _paramiko_stub.AutoAddPolicy = mock.MagicMock(name="AutoAddPolicy")
    sys.modules["paramiko"] = _paramiko_stub

# 8 个节点的 (os_ip, cpu_bmc_ip, npu_bmc_ip)，用于注入环境变量密码
NODE_IPS = [
    ("141.61.54.220", "141.61.54.217", "141.61.54.193"),
    ("141.61.54.216", "141.61.54.213", "141.61.54.196"),
    ("141.61.54.212", "141.61.54.209", "141.61.54.202"),
    ("141.61.54.208", "141.61.54.205", "141.61.54.199"),
    ("141.61.54.180", "141.61.54.177", "141.61.54.190"),
    ("141.61.54.176", "141.61.54.173", "141.61.54.187"),
    ("141.61.54.172", "141.61.54.169", "141.61.54.184"),
    ("141.61.54.168", "141.61.54.165", "141.61.54.181"),
]


def _env_key(kind, ip):
    return "POWERMON_{}_{}".format(kind, str(ip).replace(".", "_"))


def inject_all_passwords():
    """注入全部 24 个密码环境变量，保证模块 import 时 NODES 能成功求值。"""
    for o, c, n in NODE_IPS:
        os.environ[_env_key("OS", o)] = "os_" + o
        os.environ[_env_key("CPU_BMC", c)] = "cpu_" + c
        os.environ[_env_key("NPU_BMC", n)] = "npu_" + n


def clear_passwords():
    for k in list(os.environ):
        if k.startswith("POWERMON_"):
            del os.environ[k]


inject_all_passwords()

import power_monitor_950 as pm  # noqa: E402

# ---------------------------------------------------------------------------
# 测试样例数据
# ---------------------------------------------------------------------------

NPU_SMI_SAMPLE = (
    "+----+-------------+----+----------------+\n"
    "| NPU| Name        |Health| Power(W) Temp(C) |\n"
    "+----+-------------+----+----------------+\n"
    "| 0  | Ascend950DT | OK | 391.6 52         |\n"
    "|    | NA          |    | 0  0 / 0 96180 / 98304 |\n"
    "+----+-------------+----+----------------+\n"
)

NPU_SMI_MULTI = (
    "+----+-------------+----+----------------+\n"
    "| 0  | Ascend950DT | OK | 391.6 52         |\n"
    "|    | NA          |    | 0  0 / 0 96180 / 98304 |\n"
    "| 1  | Ascend950DT | OK | 385.2 51         |\n"
    "|    | NA          |    | 0  0 / 0 96000 / 98304 |\n"
    "+----+-------------+----+----------------+\n"
)

NPU_SMI_NO_POWER = (
    "+----+-------------+----+----------------+\n"
    "| 0  | Ascend950DT | Error | -               |\n"
    "|    | NA          |    | 0  0 / 0 96180 / 98304 |\n"
    "+----+-------------+----+----------------+\n"
)

TOP_SAMPLE = (
    "top - 10:00:00 up 1 day,  2 users,  load average: 0.00, 0.00, 0.00\n"
    "Tasks: 100 total,   1 running,  99 sleeping\n"
    "%Cpu(s): 25.2 us, 10.0 sy,  0.0 ni, 64.0 id,  0.0 wa,  0.0 hi,  0.8 si,  0.0 st\n"
    "KiB Mem : 1000000 total\n"
    "\n"
    "  PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND\n"
    "  123 root      20   0  100g   10g   9g   R  120.5   2.0  10:00.00 vllm.entrypoints\n"
    "  456 root      20   0    1g   1g   1g   S    0.3   0.1   0:00.01 bash\n"
)


class TestGetPassword(unittest.TestCase):
    """密码环境变量读取逻辑。"""

    def test_reads_password_from_env(self):
        os.environ["POWERMON_OS_10_0_0_1"] = "secret123"
        self.assertEqual(pm._get_password("OS", "10.0.0.1"), "secret123")

    def test_none_ip_returns_none(self):
        self.assertIsNone(pm._get_password("CPU_BMC", None))

    def test_missing_env_raises_systemexit(self):
        with self.assertRaises(SystemExit) as ctx:
            pm._get_password("OS", "192.168.1.99")
        self.assertIn("POWERMON_OS_192_168_1_99", str(ctx.exception))

    def test_empty_env_raises_systemexit(self):
        os.environ["POWERMON_OS_10_0_0_2"] = ""
        with self.assertRaises(SystemExit):
            pm._get_password("OS", "10.0.0.2")

    def test_env_name_uses_underscores(self):
        # 验证点号被替换为下划线
        os.environ["POWERMON_NPU_BMC_10_0_0_3"] = "p"
        self.assertEqual(pm._get_password("NPU_BMC", "10.0.0.3"), "p")


class TestNodesConfig(unittest.TestCase):
    """NODES 配置表。"""

    def test_nodes_count_and_structure(self):
        self.assertEqual(len(pm.NODES), 8)
        for node in pm.NODES:
            self.assertEqual(len(node), 10)
            self.assertIn(node[0], ("P", "D"))

    def test_passwords_resolved_from_env(self):
        self.assertEqual(pm.NODES[0][3], "os_141.61.54.220")
        self.assertEqual(pm.NODES[0][6], "cpu_141.61.54.217")
        self.assertEqual(pm.NODES[0][9], "npu_141.61.54.193")
        # 密码字段不应再是占位字符串
        for node in pm.NODES:
            self.assertNotIn(node[3], ("os_password", "cpu_bmc_password", "npu_bmc_password"))


class TestParseNpuSmi(unittest.TestCase):
    """npu-smi 解析器。"""

    def test_single_die(self):
        dies = pm.parse_npu_smi_output(NPU_SMI_SAMPLE)
        self.assertEqual(len(dies), 1)
        d = dies[0]
        self.assertEqual(d["npu"], 0)
        self.assertEqual(d["name"], "Ascend950DT")
        self.assertAlmostEqual(d["power"], 391.6)
        self.assertAlmostEqual(d["aicore"], 0.0)
        self.assertAlmostEqual(d["hbm_percent"], 96180 / 98304 * 100, places=2)

    def test_multiple_dies(self):
        dies = pm.parse_npu_smi_output(NPU_SMI_MULTI)
        self.assertEqual(len(dies), 2)
        self.assertEqual([d["npu"] for d in dies], [0, 1])
        self.assertAlmostEqual(dies[1]["power"], 385.2)

    def test_power_dash_returns_none(self):
        dies = pm.parse_npu_smi_output(NPU_SMI_NO_POWER)
        self.assertEqual(len(dies), 1)
        self.assertIsNone(dies[0]["power"])

    def test_empty_output(self):
        self.assertEqual(pm.parse_npu_smi_output(""), [])


class TestParseTop(unittest.TestCase):
    """top 解析器。"""

    def test_parse_vllm_and_system_cpu(self):
        vllm, sys_cpu = pm.parse_top_output(TOP_SAMPLE)
        self.assertAlmostEqual(vllm, 120.5)
        self.assertAlmostEqual(sys_cpu, 36.0)

    def test_no_vllm_process(self):
        text = (
            "%Cpu(s): 10.0 us, 10.0 sy, 80.0 id\n"
            "  PID USER  PR  NI  %CPU %MEM   COMMAND\n"
            "  1 root   20   0   1.0  0.0   bash\n"
        )
        vllm, sys_cpu = pm.parse_top_output(text)
        self.assertAlmostEqual(vllm, 0.0)
        self.assertAlmostEqual(sys_cpu, 20.0)

    def test_no_header_returns_none_vllm(self):
        text = "%Cpu(s): 10.0 us, 10.0 sy, 80.0 id\n"
        vllm, sys_cpu = pm.parse_top_output(text)
        self.assertIsNone(vllm)
        self.assertAlmostEqual(sys_cpu, 20.0)

    def test_no_cpu_line(self):
        vllm, sys_cpu = pm.parse_top_output("top - 10:00:00 up 1 day\n")
        self.assertIsNone(vllm)
        self.assertIsNone(sys_cpu)


class TestIpmitoolPower(unittest.TestCase):
    """IPMI 底层执行与功耗解析。"""

    def test_success_parses_watts(self):
        result = types.SimpleNamespace(returncode=0, stdout="Instantaneous power reading: 1800 Watts")
        with mock.patch.object(pm.subprocess, "run", return_value=result) as run:
            power = pm._ipmitool_power("1.2.3.4", "admin", "pwd", 17)
        self.assertEqual(power, 1800.0)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "ipmitool")
        self.assertIn("-P", cmd)
        self.assertIn("dcmi", cmd)

    def test_nonzero_returncode_returns_none(self):
        result = types.SimpleNamespace(returncode=1, stdout="")
        with mock.patch.object(pm.subprocess, "run", return_value=result):
            self.assertIsNone(pm._ipmitool_power("1.2.3.4", "admin", "pwd", 17))

    def test_exception_returns_none(self):
        with mock.patch.object(pm.subprocess, "run", side_effect=Exception("boom")):
            self.assertIsNone(pm._ipmitool_power("1.2.3.4", "admin", "pwd", 17))


class TestGetIpmiPower(unittest.TestCase):
    """IPMI cipher 重试逻辑。"""

    def test_first_cipher_succeeds(self):
        with mock.patch.object(pm.time, "sleep"), \
             mock.patch.object(pm, "_ipmitool_power", return_value=1800.0) as ip:
            self.assertEqual(pm.get_ipmi_power("h", "u", "p"), 1800.0)
        self.assertEqual(ip.call_count, 1)

    def test_retries_until_success(self):
        with mock.patch.object(pm.time, "sleep"), \
             mock.patch.object(pm, "_ipmitool_power", side_effect=[None, None, 2000.0]) as ip:
            self.assertEqual(pm.get_ipmi_power("h", "u", "p"), 2000.0)
        self.assertEqual(ip.call_count, 3)

    def test_all_ciphers_fail_returns_none(self):
        with mock.patch.object(pm.time, "sleep"), \
             mock.patch.object(pm, "_ipmitool_power", return_value=None) as ip:
            self.assertIsNone(pm.get_ipmi_power("h", "u", "p"))
        self.assertEqual(ip.call_count, 6)


class TestSshExecute(unittest.TestCase):
    """SSH 执行（mock paramiko）。"""

    def test_connect_with_password_and_read_output(self):
        client = mock.MagicMock()
        channel = mock.MagicMock()
        channel.exit_status_ready.return_value = True
        channel.recv_ready.return_value = False
        channel.recv_stderr_ready.return_value = False
        transport = mock.MagicMock()
        transport.open_session.return_value = channel
        client.get_transport.return_value = transport

        with mock.patch.object(pm.paramiko, "SSHClient", return_value=client) as ssh_cls:
            out, err = pm.ssh_execute("1.2.3.4", "root", "secret", "npu-smi info")

        ssh_cls.assert_called_once()
        client.set_missing_host_key_policy.assert_called_once()
        client.connect.assert_called_once()
        kwargs = client.connect.call_args.kwargs
        self.assertEqual(kwargs["hostname"], "1.2.3.4")
        self.assertEqual(kwargs["username"], "root")
        self.assertEqual(kwargs["password"], "secret")
        client.close.assert_called_once()
        self.assertEqual(out, "")
        self.assertEqual(err, "")


class TestQueryNode(unittest.TestCase):
    """单节点采集聚合（mock SSH/IPMI）。"""

    NODE = ["P", "10.0.0.1", "root", "os_pw",
            "10.0.0.2", "admin", "cpu_pw",
            "10.0.0.3", "admin", "npu_pw"]

    @mock.patch.object(pm, "get_ipmi_power")
    @mock.patch.object(pm, "ssh_execute")
    def test_success(self, ssh, ipmi):
        def ssh_side(host, user, pwd, cmd):
            if "npu-smi" in cmd:
                return NPU_SMI_SAMPLE, ""
            return TOP_SAMPLE, ""
        ssh.side_effect = ssh_side
        ipmi.side_effect = [1800.0, 2800.0]

        result = pm.query_node(self.NODE)
        self.assertEqual(result["role"], "P")
        self.assertEqual(result["node_ip"], "10.0.0.1")
        self.assertAlmostEqual(result["avg_aicore"], 0.0)
        self.assertAlmostEqual(result["avg_npu_power"], 391.6)
        self.assertAlmostEqual(result["avg_hbm_percent"], 96180 / 98304 * 100, places=2)
        self.assertAlmostEqual(result["vllm_cpu"], 120.5, places=1)
        self.assertAlmostEqual(result["total_cpu"], 36.0)
        self.assertEqual(result["cpu_bmc_power"], 1800)
        self.assertEqual(result["npu_bmc_power"], 2800)
        self.assertEqual(result["error"], "")

    @mock.patch.object(pm, "get_ipmi_power")
    @mock.patch.object(pm, "ssh_execute")
    def test_collect_errors_recorded(self, ssh, ipmi):
        ssh.side_effect = Exception("boom")
        ipmi.return_value = None

        result = pm.query_node(self.NODE)
        self.assertIn("npu-smi failed", result["error"])
        self.assertIn("top failed", result["error"])
        self.assertIn("CPU BMC power read returned None", result["error"])
        self.assertIn("NPU BMC power read returned None", result["error"])
        # 全部失败时数值字段应为 None
        self.assertIsNone(result["avg_aicore"])
        self.assertIsNone(result["cpu_bmc_power"])


class TestMonitor(unittest.TestCase):
    """Monitor 类：初始化与打印。"""

    def test_init_creates_csv_files(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.getcwd()
            os.chdir(d)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    mon = pm.Monitor(pm.NODES, 5, "glm51", "test")
                self.assertTrue(os.path.isdir(mon.log_dir))
                self.assertEqual(len(mon.file_paths), len(pm.NODES))
                for path in mon.file_paths.values():
                    with open(path, encoding="utf-8") as f:
                        header = f.readline().strip()
                    self.assertTrue(header.startswith("timestamp"))
                    self.assertIn("avg_aicore", header)
            finally:
                os.chdir(old)

    def test_print_row_output(self):
        data = {
            "timestamp": "2026-01-01 00:00:00",
            "node_ip": "1.2.3.4",
            "role": "P",
            "avg_aicore": 85.2,
            "avg_npu_power": 380.5,
            "avg_hbm_percent": 72.3,
            "vllm_cpu": 120.5,
            "total_cpu": 75.2,
            "cpu_bmc_power": 1850,
            "npu_bmc_power": 2800,
            "error": "",
        }
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pm.Monitor._print_row(None, data)
        out = buf.getvalue()
        self.assertIn("node=1.2.3.4", out)
        self.assertIn("AICore=85.20%", out)
        self.assertIn("CPU_BMC_Power=1850.00W", out)

    def test_print_row_none_values(self):
        data = {
            "timestamp": "2026-01-01 00:00:00",
            "node_ip": "1.2.3.4",
            "role": "D",
            "avg_aicore": None,
            "avg_npu_power": None,
            "avg_hbm_percent": None,
            "vllm_cpu": None,
            "total_cpu": None,
            "cpu_bmc_power": None,
            "npu_bmc_power": None,
            "error": "some error",
        }
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pm.Monitor._print_row(None, data)
        out = buf.getvalue()
        self.assertIn("N/A", out)
        self.assertIn("ERR=some error", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
