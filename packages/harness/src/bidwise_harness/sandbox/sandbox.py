"""Sandbox：执行隔离（W2 简版 subprocess + 白名单 + 环境感知）。

核心思想 —— 白名单的三个维度（缺一不可）：
    1. 命令白名单 —— 只允许执行极小集合的命令，其余全拒（默认拒绝）；
    2. 路径白名单 —— 只能碰允许目录，系统关键目录一律拒绝；
    3. 资源白名单 —— 超时、联网、内存（W2 简版能严格限「超时 + 联网」，内存需 Docker）。

环境划分（三层）：
    宿主环境 Host（真实服务器，❌ 永远不碰）
      → 沙箱环境 Sandbox（受限执行，✅ 危险操作在这跑）
      → 工作区 Workspace（沙箱内专属目录，✅ 读写文件都在这）

环境感知 + 配置外置：
    白名单、危险路径等配置放在 config/sandbox.json（配置与代码分离），
    程序用 APP_ENV 感知环境、按分级策略决定隔离强度。
"""

import json
import logging
import os
import shlex
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# ===========================================================================
# 默认配置（config/sandbox.json 读不到时的兜底）
# ===========================================================================

# 内置默认配置：和 config/sandbox.json 内容一致，作为「读不到配置文件」时的
# 兜底，保证程序不会因为配置文件缺失而崩溃。
_DEFAULT_CONFIG = {
    "allowed_commands": ["python", "ls", "dir", "cat", "type", "mkdir", "echo", "pwd"],
    "denied_commands": ["rm", "del", "shutdown", "reboot", "format", "mkfs", "dd"],
    "network_commands": ["curl", "wget", "ping", "nc", "ssh", "scp", "git"],
    "forbidden_paths": [
        "/etc", "/root", "/var", "/usr", "/bin", "/sbin", "/tmp",
        "~/.ssh", "c:\\windows", "c:\\users", "c:\\program files",
    ],
    "environments": {
        "development": {
            "isolation": "subprocess",
            "allow_network": True,
            "allow_paths": ["./.sandbox"],
            "timeout": 10,
            "memory_mb": 512,
        },
        "production": {
            "isolation": "docker",
            "allow_network": False,
            "allow_paths": ["/sandbox/workspace"],
            "timeout": 5,
            "memory_mb": 256,
        },
    },
}

# 默认配置文件路径（相对项目根）。可用环境变量 SANDBOX_CONFIG 覆盖。
DEFAULT_CONFIG_PATH = "config/sandbox.json"


def load_config(config_path: str = None) -> dict:
    """读取沙箱配置 JSON，返回配置字典。

    读取优先级：
        1. 显式传入 config_path；
        2. 环境变量 SANDBOX_CONFIG；
        3. 默认 config/sandbox.json。

    读不到（文件不存在 / JSON 格式错误）则回退内置默认，保证不崩。
    """
    path = config_path or os.getenv("SANDBOX_CONFIG") or DEFAULT_CONFIG_PATH
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
        logger.info("已加载沙箱配置：%s", path)
        return config
    except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        logger.warning("无法读取配置 %s，回退内置默认：%s", path, exc)
        return _DEFAULT_CONFIG


class SandboxDeniedError(Exception):
    """命令被沙箱白名单拒绝时抛出。"""


class Sandbox:
    """执行隔离：危险命令在受限子进程里跑，白名单三层校验 + 环境感知。"""

    def __init__(
        self,
        work_dir: str = "./.sandbox",
        env: str = None,
        config_path: str = None,
    ) -> None:
        # 加载配置（外置 JSON，读不到则回退内置默认）
        config = load_config(config_path)

        # 环境感知：优先用显式传入的 env，否则读 APP_ENV（默认 development）
        self.env = env or os.getenv("APP_ENV", "development")
        environments = config.get("environments", {})
        self.policy = environments.get(self.env, environments.get("development", {}))

        # 工作区（第 3 层）：Agent 读写的文件都在这，cwd 限制相对路径出不去
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)

        # 三层白名单配置（从配置文件读入）
        self.allowed_commands = set(config.get("allowed_commands", []))
        self.denied_commands = set(config.get("denied_commands", []))
        self.network_commands = set(config.get("network_commands", []))
        self.forbidden_paths = tuple(config.get("forbidden_paths", []))
        self.allow_paths = self.policy.get("allow_paths", [])
        self.allow_network = self.policy.get("allow_network", True)

        logger.info(
            "Sandbox 初始化：env=%s, isolation=%s, allow_network=%s, work_dir=%s",
            self.env,
            self.policy.get("isolation"),
            self.allow_network,
            self.work_dir,
        )

    # ------------------------------------------------------------------
    # 白名单校验
    # ------------------------------------------------------------------
    def is_safe_command(self, command: str) -> bool:
        """判断命令是否安全（三个维度全通过才 True）。

        1. 命令白名单（+ 黑名单双保险）
        2. 路径白名单
        3. 资源白名单（联网）
        """
        main = self._extract_main_command(command)

        # 维度 1：命令白名单 + 黑名单双保险
        if main in self.denied_commands:
            logger.warning("命令 %r 命中黑名单，拒绝", main)
            return False
        if main not in self.allowed_commands:
            logger.warning("命令 %r 不在白名单，拒绝", main)
            return False

        # 维度 2：路径白名单
        if not self._check_paths(command):
            return False

        # 维度 3：资源白名单（联网）
        if not self.allow_network and main in self.network_commands:
            logger.warning("命令 %r 需要联网，但当前环境禁网，拒绝", main)
            return False

        return True

    # ------------------------------------------------------------------
    # 隔离执行
    # ------------------------------------------------------------------
    def run_isolated(self, command: str, timeout: int = None) -> str:
        """在受限子进程里执行命令。白名单不通过则拒绝执行。

        隔离手段：
            - cwd 限制在 work_dir（第 3 层 workspace），相对路径出不去
            - timeout 超时
            - capture_output 捕获输出，不直接打到宿主控制台
        """
        if not self.is_safe_command(command):
            raise SandboxDeniedError(f"命令被沙箱拒绝：{command}")

        timeout = timeout if timeout is not None else self.policy.get("timeout", 10)
        try:
            result = subprocess.run(
                command,
                shell=True,               # W2 简版用 shell=True；生产应改 shell=False + 参数列表
                cwd=str(self.work_dir),   # 工作目录限制（关键隔离手段）
                capture_output=True,      # 捕获 stdout/stderr
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"命令执行超时（>{timeout}s）") from exc

        output = (result.stdout + result.stderr).strip()
        logger.info("沙箱执行：%s -> 退出码 %s", command, result.returncode)
        return output

    # ------------------------------------------------------------------
    # 辅助：解析主命令 / 路径校验
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_main_command(command: str) -> str:
        """解析主命令：'rm -rf /' 的主命令是 'rm'。"""
        parts = shlex.split(command)
        if not parts:
            return ""
        # 去掉路径前缀：'/bin/rm' -> 'rm'
        return Path(parts[0]).name.lower()

    def _check_paths(self, command: str) -> bool:
        """路径白名单：危险路径黑名单 + 绝对路径必须在允许目录内。

        W2 简版边界：路径匹配用「字符串前缀」，不做真实路径解析（跨平台
        resolve 容易出错）。完整版留给 W6 Docker 的卷挂载隔离。
        """
        lowered = command.lower()

        # 1. 危险路径黑名单（系统关键目录，跨平台兜底）
        for forbidden in self.forbidden_paths:
            if forbidden in lowered:
                logger.warning("命令包含危险路径 %r，拒绝", forbidden)
                return False

        # 2. 绝对路径必须落在 allow_paths 内
        for token in shlex.split(command):
            if self._is_absolute_path(token):
                if not any(token.startswith(p) for p in self.allow_paths):
                    logger.warning("命令引用越界路径 %r，拒绝", token)
                    return False
        return True

    @staticmethod
    def _is_absolute_path(token: str) -> bool:
        """判断 token 是否绝对路径（Unix /xxx 或 Windows 盘符:\\xxx）。"""
        return token.startswith("/") or (len(token) >= 2 and token[1] == ":")
