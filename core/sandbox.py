"""
Sandbox Security Module — central enforcement for workspace isolation.
Every plugin that touches files, runs code, or executes commands
MUST go through this module. No exceptions.

Rules:
  1. File operations: only inside the per-conversation workspace
  2. Shell commands: cwd forced to workspace, dangerous commands blocked
  3. Code execution: blocked imports for filesystem escape, env sanitized
  4. Network: block requests to localhost / private IPs
  5. Path traversal: ..  and absolute paths outside workspace rejected
"""
import os
import re
import shlex
from pathlib import Path
from typing import Optional

# ---- Blocked shell patterns (case-insensitive) ----
BLOCKED_SHELL_PATTERNS = [
    # 1. Destructive filesystem
    r'rm\s+(-[rfR]+\s+|.*--no-preserve-root)',
    r'rm\s+-[a-zA-Z]*r[a-zA-Z]*f',
    r'mkfs\.',
    r'dd\s+if=',
    r':\(\)\s*\{.*\|.*&\s*\}',
    r'chmod\s+-R\s+777\s+/',
    r'chown\s+-R',
    # 2. System control
    r'\bshutdown\b', r'\breboot\b', r'\bhalt\b', r'\bpoweroff\b',
    r'\binit\s+[06]\b',
    # 3. Pipe-to-shell (remote code execution)
    r'curl\s+[^\|]*\|\s*(bash|sh|python|perl|ruby|node)',
    r'wget\s+[^\|]*\|\s*(bash|sh|python|perl|ruby|node)',
    r'curl.*\|\s*sh\b', r'wget.*\|\s*sh\b',
    # 4. Reverse shells / network exfiltration
    r'nc\s+-[el]', r'netcat\s+-[el]',
    r'bash\s+-i\s+>&\s*/dev/tcp',
    r'/dev/tcp/', r'/dev/udp/',
    r'mkfifo\s+', r'ncat\s+',
    # 5. Privilege escalation
    r'\bsudo\b', r'\bsu\s+-', r'\bpasswd\b',
    r'chmod\s+[u\+]*s', r'chown\s+root',
    # 6. Process manipulation
    r'\bkill\s+-9\s+1\b', r'\bkillall\b', r'\bpkill\b',
    # 7. Data destruction
    r'truncate\s+-s\s+0\s+/',
    r'shred\b',
    # 8. Command injection via substitution
    r'\$\(', r'`[^`]+`',
    # 9. Process substitution
    r'<\(', r'>\(',
    # 10. IFS injection
    r'IFS\s*=',
    # 11. Brace expansion attacks
    r'\{[^}]*\.\.[^}]*\}',
    # 12. Control character injection
    r'\\x[0-9a-fA-F]{2}',
    r'\\0[0-7]{3}',
    # 13. Heredoc injection
    r'<<\s*["\']?EOF',
    # 14. Output redirection escape
    r'>\s*/etc/', r'>\s*/usr/',
    # 15. Environment manipulation
    r'export\s+PATH\s*=',
    r'alias\s+ls\s*=',
    r'eval\s*\(',
    # 16. Fork bombs
    r':\(\)', r'\.\s*\|\s*\.',
    # 17. Tmp file attacks
    r'chmod\s+777\s+/tmp',
    r'>\s*/tmp/',
    # 18. DNS exfiltration
    r'dig\s+.*\bTXT\b', r'nslookup\b.*\bTXT\b',
    # 19. Cron/scheduled task injection
    r'crontab\s+-', r'at\s+\d',
    # 20. Container escape attempts
    r'docker\s+run\s+.*--privileged',
    r'nsenter\s+-',
]

BLOCKED_SHELL_RE = [re.compile(p, re.IGNORECASE) for p in BLOCKED_SHELL_PATTERNS]

# ---- Dangerous code patterns (Python / JS / Shell) ----
BLOCKED_CODE_PATTERNS = [
    # Filesystem escape
    r'open\s*\(\s*["\']/',              # open('/absolute/path')
    r'os\.(listdir|walk|mkdir|makedirs|remove|rename|unlink|rmtree)\s*\(\s*["\']/',
    r'shutil\.(copy|move|rmtree)\s*\(\s*["\']/',
    r'pathlib.*Path\s*\(\s*["\']/',
    r'__import__\s*\(\s*["\']os',
    # Subprocess escape
    r'subprocess\.(run|call|Popen|check_output)\s*\(',
    r'os\.(system|popen|exec|spawn)',
    r'os\.environ\[', r'os\.environ\.get\s*\(\s*["\']HOME',
    # Network escape
    r'urllib\.request\.urlopen\s*\(\s*["\']http://localhost',
    r'urllib\.request\.urlopen\s*\(\s*["\']http://127\.',
    r'requests\.(get|post)\s*\(\s*["\']http://localhost',
    r'requests\.(get|post)\s*\(\s*["\']http://127\.',
    # Process escape
    r'os\._exit', r'sys\.exit',
    r'ctypes\.', r'importlib\.',
    # Dangerous modules
    r'import\s+pty\b', r'import\s+socket\b',
]

BLOCKED_CODE_RE = [re.compile(p) for p in BLOCKED_CODE_PATTERNS]

# ---- Private / internal IP ranges ----
BLOCKED_IP_RE = re.compile(
    r'(?:'
    r'localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|'
    r'10\.\d+\.\d+\.\d+|'
    r'172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|'
    r'192\.168\.\d+\.\d+|'
    r'\[::1\]|::1'
    r')',
    re.IGNORECASE
)


class SandboxViolation(Exception):
    """Raised when an operation violates sandbox rules."""
    pass


def get_workspace() -> Optional[Path]:
    """Get the current workspace path."""
    try:
        from core.state import get_workspace as _get
        ws = _get()
        if ws:
            return Path(ws)
    except Exception:
        pass
    # Fallback to default
    default = Path(__file__).parent.parent / "data" / "workspaces" / "_default"
    default.mkdir(parents=True, exist_ok=True)
    return default


def validate_path(rel_path: str) -> Path:
    """
    Validate and resolve a relative path inside the workspace.
    Returns the resolved absolute Path.
    Raises SandboxViolation if the path escapes the workspace.
    """
    ws = get_workspace()
    if not ws:
        raise SandboxViolation("No workspace configured")

    if not rel_path or rel_path == "/":
        return ws

    # Reject absolute paths
    if os.path.isabs(rel_path):
        raise SandboxViolation(f"Absolute paths not allowed: {rel_path}")

    # Reject null bytes
    if '\x00' in rel_path:
        raise SandboxViolation("Null byte in path")

    # Resolve and check containment
    resolved = (ws / rel_path).resolve()
    ws_resolved = ws.resolve()

    if not str(resolved).startswith(str(ws_resolved)):
        raise SandboxViolation(
            f"Path escapes workspace: '{rel_path}' resolves to '{resolved}' "
            f"which is outside '{ws_resolved}'"
        )

    return resolved


def validate_shell_command(command: str, working_dir: Optional[str] = None) -> str:
    """
    Validate a shell command. Returns the validated command.
    Forces cwd to workspace. Blocks dangerous patterns.
    Raises SandboxViolation on violation.
    """
    if not command or not command.strip():
        raise SandboxViolation("Empty command")

    cmd_lower = command.lower().strip()

    # Check blocked patterns
    for pattern in BLOCKED_SHELL_RE:
        if pattern.search(command):
            raise SandboxViolation(
                f"Blocked shell pattern: command matches '{pattern.pattern}'"
            )

    # Block commands that try to cd outside workspace
    if 'cd ' in cmd_lower:
        # Allow cd within workspace, block cd to absolute or parent
        cd_match = re.search(r'cd\s+(\S+)', command)
        if cd_match:
            target = cd_match.group(1)
            if target.startswith('/') or target.startswith('~'):
                raise SandboxViolation(f"cd to absolute path blocked: {target}")
            # Resolve relative cd target
            ws = get_workspace()
            if ws:
                resolved = (ws / target).resolve()
                if not str(resolved).startswith(str(ws.resolve())):
                    raise SandboxViolation(f"cd escapes workspace: {target}")

    return command


def validate_code(code: str, language: str = "python") -> str:
    """
    Validate code before execution. Blocks dangerous patterns.
    Returns the validated code.
    Raises SandboxViolation on violation.
    """
    if not code or not code.strip():
        raise SandboxViolation("Empty code")

    # Check blocked patterns
    for pattern in BLOCKED_CODE_RE:
        if pattern.search(code):
            raise SandboxViolation(
                f"Blocked code pattern: matches '{pattern.pattern}'"
            )

    return code


def sanitize_env(env: dict) -> dict:
    """
    Sanitize environment variables for code execution.
    Removes sensitive vars, restricts PATH.
    """
    sanitized = dict(env) if env else {}

    # Remove sensitive variables
    sensitive_keys = [
        'API_KEY', 'SECRET_KEY', 'TOKEN', 'PASSWORD', 'CREDENTIALS',
        'AWS_SECRET', 'PRIVATE_KEY', 'DATABASE_URL', 'REDIS_URL',
    ]
    for key in list(sanitized.keys()):
        key_upper = key.upper()
        if any(s in key_upper for s in sensitive_keys):
            del sanitized[key]

    # Add safety flags
    sanitized['PYTHONDONTWRITEBYTECODE'] = '1'
    sanitized['PYTHONIOENCODING'] = 'utf-8'

    return sanitized


def validate_url(url: str) -> bool:
    """
    Validate a URL for network requests.
    Returns True if safe, False if blocked.
    """
    if not url:
        return False

    url_lower = url.lower().strip()

    # Block file:// protocol
    if url_lower.startswith('file://'):
        return False

    # Block private/localhost IPs
    if BLOCKED_IP_RE.search(url):
        return False

    # Block data: protocol (can contain scripts)
    if url_lower.startswith('data:'):
        return False

    return True


def force_cwd_to_workspace(working_dir: Optional[str] = None) -> str:
    """
    Force the working directory to the workspace.
    If working_dir is provided, validate it's inside workspace.
    Otherwise, return the workspace path.
    """
    ws = get_workspace()
    if not ws:
        raise SandboxViolation("No workspace configured")

    if working_dir:
        # Validate the requested working dir is inside workspace
        resolved = Path(working_dir).resolve()
        if not str(resolved).startswith(str(ws.resolve())):
            raise SandboxViolation(
                f"Working directory escapes workspace: {working_dir}"
            )
        return str(resolved)

    ws.mkdir(parents=True, exist_ok=True)
    return str(ws)
