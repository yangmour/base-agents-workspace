"""从与命令行客户端相同的环境中解析由运维人员维护的路径。"""
import os
from pathlib import Path


def location(key: str, default: Path) -> Path:
    return Path(os.environ.get(key) or default).expanduser().absolute()


def config_dir() -> Path:
    return location("XDG_CONFIG_HOME", Path.home() / ".config") / "infra-mcp"


def profile_file() -> Path:
    return location("INFRA_MCP_CONFIG", config_dir() / "profiles.json")
