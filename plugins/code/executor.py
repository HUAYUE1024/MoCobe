"""
Code Executor Plugin - Safe code execution with sandbox isolation.
All code runs inside the per-conversation workspace with restricted environment.
"""
import subprocess
import sys
import os
import tempfile
import json
import time
from pathlib import Path

from core.plugin_system import PluginBase, PluginMeta
from core.sandbox import validate_code, force_cwd_to_workspace, sanitize_env, SandboxViolation


class CodeExecutorPlugin(PluginBase):
    """Execute code in a sandboxed environment with timeout protection."""

    SUPPORTED_LANGUAGES = {
        "python": {"ext": ".py", "cmd": [sys.executable]},
        "javascript": {"ext": ".js", "cmd": ["node"]},
        "js": {"ext": ".js", "cmd": ["node"]},
        "shell": {"ext": ".sh", "cmd": ["bash"]},
        "bash": {"ext": ".sh", "cmd": ["bash"]},
        "powershell": {"ext": ".ps1", "cmd": ["powershell", "-Command"]},
    }

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="code_executor",
            version="1.0.0",
            description="Execute code in multiple languages with sandbox isolation",
            plugin_type="tool",
            category="code",
            tags=["code", "execution", "python", "javascript", "shell"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "code_executor",
                "description": "Execute code in a sandboxed environment. Supports Python, JavaScript, Shell. Returns stdout, stderr, and exit code.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "language": {
                            "type": "string",
                            "enum": ["python", "javascript", "js", "shell", "bash"],
                            "description": "The programming language to execute",
                        },
                        "code": {
                            "type": "string",
                            "description": "The code to execute",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Execution timeout in seconds (default: 30)",
                            "default": 30,
                        },
                        "working_dir": {
                            "type": "string",
                            "description": "Working directory for execution (optional)",
                        },
                    },
                    "required": ["language", "code"],
                },
            },
        }

    def validate_input(self, **kwargs) -> bool:
        language = kwargs.get("language", "")
        code = kwargs.get("code", "")
        if not language or not code:
            return False
        if language.lower() not in self.SUPPORTED_LANGUAGES:
            return False
        return True

    def execute(self, **kwargs) -> dict:
        language = kwargs.get("language", "python").lower()
        code = kwargs.get("code", "")
        timeout = kwargs.get("timeout", 30)

        # Validate code against sandbox rules
        try:
            code = validate_code(code, language)
        except SandboxViolation as e:
            return {"success": False, "error": f"安全限制: {e}"}

        # Force CWD to workspace
        try:
            working_dir = force_cwd_to_workspace()
        except SandboxViolation as e:
            return {"success": False, "error": f"工作区错误: {e}"}

        lang_config = self.SUPPORTED_LANGUAGES.get(language)
        if not lang_config:
            return {"success": False, "error": f"Unsupported language: {language}"}

        # Create temp file INSIDE workspace (not system temp)
        ws_tmp = Path(working_dir) / ".tmp"
        ws_tmp.mkdir(exist_ok=True)
        temp_file = str(ws_tmp / f"_exec_{int(time.time()*1000)}{lang_config['ext']}")

        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                f.write(code)

            cmd = lang_config["cmd"] + [temp_file]

            # Sanitize environment
            env = sanitize_env(os.environ.copy())

            start_time = time.time()
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=working_dir,
                env=env,
                preexec_fn=_set_resource_limits if os.name != "nt" else None,
            )
            elapsed = time.time() - start_time

            return {
                "success": result.returncode == 0,
                "stdout": result.stdout[-5000:] if result.stdout else "",
                "stderr": result.stderr[-3000:] if result.stderr else "",
                "exit_code": result.returncode,
                "execution_time": round(elapsed, 3),
                "sandbox": "workspace",
            }

        except subprocess.TimeoutExpired:
            return {"success": False, "error": f"Execution timed out after {timeout}s", "timeout": True}
        except FileNotFoundError:
            return {"success": False, "error": f"Runtime not found for {language}. Is {lang_config['cmd'][0]} installed?"}
        except Exception as e:
            return {"success": False, "error": str(e)}
        finally:
            try:
                os.unlink(temp_file)
            except OSError:
                pass


def _set_resource_limits():
    """Set resource limits for subprocess on Unix systems."""
    try:
        import resource
        # Limit CPU time to 60 seconds
        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
        # Limit memory to 512MB
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    except (ImportError, ValueError):
        pass


class CodeAnalyzerPlugin(PluginBase):
    """Analyze code for errors, complexity, and style issues."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="code_analyzer",
            version="1.0.0",
            description="Analyze code for syntax errors, style issues, and complexity",
            plugin_type="tool",
            category="code",
            tags=["code", "analysis", "lint", "review"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "code_analyzer",
                "description": "Analyze code for syntax errors, potential issues, and provide improvement suggestions.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "The code to analyze",
                        },
                        "language": {
                            "type": "string",
                            "description": "Programming language (default: python)",
                            "default": "python",
                        },
                    },
                    "required": ["code"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        code = kwargs.get("code", "")
        language = kwargs.get("language", "python")

        if not code:
            return {"success": False, "error": "No code provided"}

        issues = []
        suggestions = []

        if language in ("python", "py"):
            issues, suggestions = self._analyze_python(code)
        elif language in ("javascript", "js"):
            issues, suggestions = self._analyze_js(code)

        return {
            "success": True,
            "language": language,
            "issues": issues,
            "suggestions": suggestions,
            "line_count": len(code.split("\n")),
            "char_count": len(code),
        }

    def _analyze_python(self, code: str) -> tuple[list, list]:
        issues = []
        suggestions = []

        # Syntax check
        try:
            compile(code, "<string>", "exec")
        except SyntaxError as e:
            issues.append({"type": "syntax_error", "line": e.lineno, "message": str(e.msg)})

        lines = code.split("\n")
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            # Common issues
            if "import *" in stripped:
                issues.append({"type": "warning", "line": i, "message": "Wildcard import detected"})
            if "print(" in stripped and not stripped.startswith("#"):
                suggestions.append({"type": "info", "line": i, "message": "Consider using logging instead of print"})
            if len(line) > 120:
                suggestions.append({"type": "style", "line": i, "message": f"Line exceeds 120 chars ({len(line)})"})
            if "\t" in line and "    " in line:
                issues.append({"type": "style", "line": i, "message": "Mixed tabs and spaces"})

        return issues, suggestions

    def _analyze_js(self, code: str) -> tuple[list, list]:
        issues = []
        suggestions = []
        lines = code.split("\n")
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            if "var " in stripped:
                suggestions.append({"type": "style", "line": i, "message": "Consider using let/const instead of var"})
            if "==" in stripped and "===" not in stripped and "!=" not in stripped:
                suggestions.append({"type": "warning", "line": i, "message": "Consider using === for strict equality"})
            if "console.log" in stripped:
                suggestions.append({"type": "info", "line": i, "message": "Remove console.log before production"})
        return issues, suggestions
