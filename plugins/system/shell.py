"""
System Shell Plugin - Execute shell commands with sandbox isolation.
All commands are forced to run inside the per-conversation workspace.
"""
import subprocess
import sys
import os
import platform

try:
    import psutil
except ImportError:
    psutil = None

from core.plugin_system import PluginBase, PluginMeta
from core.sandbox import validate_shell_command, force_cwd_to_workspace, SandboxViolation


class ShellPlugin(PluginBase):
    """Execute shell commands with sandbox isolation and timeout."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="shell",
            version="2.0.0",
            description="Execute shell commands inside workspace sandbox with safety controls",
            plugin_type="tool",
            category="system",
            tags=["shell", "command", "terminal", "system", "sandbox"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "shell",
                "description": "Execute a shell command inside the workspace sandbox. CWD is forced to workspace. Dangerous commands are blocked.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "The shell command to execute (runs inside workspace)",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Timeout in seconds (default: 30)",
                            "default": 30,
                        },
                    },
                    "required": ["command"],
                },
            },
        }

    def validate_input(self, **kwargs) -> bool:
        command = kwargs.get("command", "")
        if not command:
            return False
        try:
            validate_shell_command(command)
            return True
        except SandboxViolation:
            return False

    def execute(self, **kwargs) -> dict:
        command = kwargs.get("command", "")
        timeout = kwargs.get("timeout", 30)

        # Validate command against sandbox rules
        try:
            command = validate_shell_command(command)
        except SandboxViolation as e:
            return {"success": False, "error": f"安全限制: {e}"}

        # Force CWD to workspace
        try:
            working_dir = force_cwd_to_workspace()
        except SandboxViolation as e:
            return {"success": False, "error": f"工作区错误: {e}"}

        # Sanitize environment
        env = os.environ.copy()
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        # Remove sensitive vars
        for key in list(env.keys()):
            if any(s in key.upper() for s in ['SECRET', 'TOKEN', 'PASSWORD', 'CREDENTIAL', 'API_KEY']):
                del env[key]

        if platform.system() == "Windows":
            cmd = command
        else:
            cmd = ["bash", "-c", command]

        try:
            result = subprocess.run(
                cmd if isinstance(cmd, list) else cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=working_dir,
                shell=isinstance(cmd, str),
                env=env,
            )

            return {
                "success": result.returncode == 0,
                "stdout": result.stdout[-5000:] if result.stdout else "",
                "stderr": result.stderr[-3000:] if result.stderr else "",
                "exit_code": result.returncode,
                "cwd": working_dir,
            }
        except subprocess.TimeoutExpired:
            return {"success": False, "error": f"Command timed out after {timeout}s", "timeout": True}
        except Exception as e:
            return {"success": False, "error": str(e)}


class SystemInfoPlugin(PluginBase):
    """Get system information and resource usage."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="system_info",
            version="1.0.0",
            description="Get system information, resource usage, and environment details",
            plugin_type="tool",
            category="system",
            tags=["system", "info", "monitor", "resources"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "system_info",
                "description": "Get current system information including OS, CPU, memory, disk usage, and Python environment.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "detail_level": {
                            "type": "string",
                            "enum": ["basic", "detailed"],
                            "description": "Level of detail (default: basic)",
                            "default": "basic",
                        }
                    },
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        detail_level = kwargs.get("detail_level", "basic")

        info = {
            "os": platform.system(),
            "os_version": platform.version(),
            "architecture": platform.machine(),
            "python_version": platform.python_version(),
            "hostname": platform.node(),
            "cwd": os.getcwd(),
        }

        try:
            if psutil is None:
                raise ImportError("psutil not installed")
            mem = psutil.virtual_memory()
            info["memory"] = {
                "total": f"{mem.total / (1024**3):.1f} GB",
                "available": f"{mem.available / (1024**3):.1f} GB",
                "percent": mem.percent,
            }
            info["cpu_percent"] = psutil.cpu_percent(interval=0.1)
            info["cpu_count"] = psutil.cpu_count()

            if detail_level == "detailed":
                disk = psutil.disk_usage("/")
                info["disk"] = {
                    "total": f"{disk.total / (1024**3):.1f} GB",
                    "used": f"{disk.used / (1024**3):.1f} GB",
                    "free": f"{disk.free / (1024**3):.1f} GB",
                    "percent": disk.percent,
                }
                info["python_path"] = os.environ.get("PATH", "")
                info["pip_packages"] = self._get_pip_packages()
        except Exception:
            pass

        return {"success": True, "info": info}

    @staticmethod
    def _get_pip_packages() -> list[str]:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "list", "--format=freeze"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                return result.stdout.strip().split("\n")[:50]
        except Exception:
            pass
        return []
