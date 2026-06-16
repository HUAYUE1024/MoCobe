"""
Skill Frontmatter Parser — Parse SKILL.md files with YAML frontmatter.

A SKILL.md file looks like:

    ---
    name: my-skill
    description: Does something useful
    allowed-tools: ws_read, ws_write, code_executor
    model: mimo-v2.5
    effort: high
    when_to_use: When the user asks about web development
    paths: "src/**/*.py", "tests/**"
    context: inline
    arguments: query
    shell: bash
    user-invocable: true
    disable-model-invocation: false
    ---

    Skill content here. Supports $ARGUMENTS substitution.
    Shell commands: `!ls -la` get executed and injected.
"""
import re
import yaml
import logging
from pathlib import Path
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class SkillManifest:
    """Complete skill definition parsed from SKILL.md frontmatter + body."""
    name: str = ""
    description: str = ""
    version: str = "1.0.0"
    category: str = "general"
    tags: list = field(default_factory=list)

    # --- Skill capabilities ---
    allowed_tools: list = field(default_factory=list)      # Tools auto-permitted when active
    model: str = ""                                         # Model override (empty = default)
    effort: str = ""                                        # low / medium / high / max
    when_to_use: str = ""                                   # Tells model WHEN to invoke
    paths: list = field(default_factory=list)               # Conditional activation globs
    context: str = "inline"                                 # inline | fork
    agent: str = ""                                         # Agent type for fork mode
    arguments: list = field(default_factory=list)           # Named argument declarations
    argument_hint: str = ""                                 # Hint shown in autocomplete
    shell: str = "bash"                                     # Shell for !command execution
    user_invocable: bool = True                             # Can user type /skill-name
    disable_model_invocation: bool = False                  # Prevent model from invoking
    hooks: dict = field(default_factory=dict)               # Pre/Post tool hooks
    enabled: bool = True
    installed_at: float = 0.0
    updated_at: float = 0.0

    # --- Content ---
    prompt_body: str = ""                                   # The markdown body (after frontmatter)
    file_path: str = ""                                     # Source file path
    has_files: bool = False                                 # Has files/ directory
    file_count: int = 0                                     # Number of template files

    def to_dict(self):
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "category": self.category,
            "tags": self.tags,
            "allowed_tools": self.allowed_tools,
            "model": self.model,
            "effort": self.effort,
            "when_to_use": self.when_to_use,
            "paths": self.paths,
            "context": self.context,
            "arguments": self.arguments,
            "shell": self.shell,
            "user_invocable": self.user_invocable,
            "enabled": self.enabled,
            "has_files": self.has_files,
            "file_count": self.file_count,
        }


def parse_skill_file(file_path: str) -> SkillManifest:
    """Parse a SKILL.md file with YAML frontmatter.
    Falls back to plain markdown if no frontmatter found."""
    path = Path(file_path)
    if not path.exists():
        return SkillManifest(name=path.stem)

    content = path.read_text(encoding="utf-8")
    return parse_skill_content(content, str(path))


def parse_skill_content(content: str, file_path: str = "") -> SkillManifest:
    """Parse skill content. Supports YAML frontmatter + markdown body."""
    manifest = SkillManifest(file_path=file_path)

    # Extract frontmatter
    fm_match = re.match(r'^---\s*\n(.*?)\n---\s*\n?', content, re.DOTALL)
    if fm_match:
        fm_text = fm_match.group(1)
        body = content[fm_match.end():]
        try:
            fm = yaml.safe_load(fm_text) or {}
        except yaml.YAMLError as e:
            logger.warning(f"YAML parse error in {file_path}: {e}")
            fm = {}
    else:
        fm = {}
        body = content

    # Map frontmatter fields to manifest
    manifest.name = fm.get("name", "")
    manifest.description = fm.get("description", "")
    manifest.version = fm.get("version", "1.0.0")
    manifest.category = fm.get("category", "general")
    manifest.tags = _ensure_list(fm.get("tags", []))
    manifest.enabled = _ensure_bool(fm.get("enabled", True))

    # Skill capability fields
    manifest.allowed_tools = _ensure_list(fm.get("allowed-tools", fm.get("allowed_tools", [])))
    manifest.model = fm.get("model", "")
    manifest.effort = fm.get("effort", "")
    manifest.when_to_use = fm.get("when_to_use", fm.get("whenToUse", ""))
    manifest.paths = _ensure_list(fm.get("paths", []))
    manifest.context = fm.get("context", "inline")
    manifest.agent = fm.get("agent", "")
    manifest.arguments = _ensure_list(fm.get("arguments", []))
    manifest.argument_hint = fm.get("argument-hint", fm.get("argument_hint", ""))
    manifest.shell = fm.get("shell", "bash")
    manifest.user_invocable = _ensure_bool(fm.get("user-invocable", fm.get("user_invocable", True)))
    manifest.disable_model_invocation = _ensure_bool(fm.get("disable-model-invocation", False))

    # Hooks
    hooks_raw = fm.get("hooks", {})
    if isinstance(hooks_raw, dict):
        manifest.hooks = hooks_raw

    # Body (prompt content)
    manifest.prompt_body = body.strip()

    # Derive name from filename if not in frontmatter
    if not manifest.name and file_path:
        manifest.name = Path(file_path).parent.name or Path(file_path).stem

    return manifest


def substitute_variables(text: str, args: str = "", skill_dir: str = "", session_id: str = "") -> str:
    """Substitute variables in skill prompt body.
    Supports: $ARGUMENTS, $ARGUMENTS[0], $0, ${SKILL_DIR}, ${SESSION_ID}"""
    text = text.replace("$ARGUMENTS", args or "")
    text = text.replace("$0", args or "")
    text = text.replace("${SKILL_DIR}", skill_dir or "")
    text = text.replace("${SESSION_ID}", session_id or "")

    # Named arguments: $ARGUMENTS[0], $1, $2 etc.
    arg_parts = args.split() if args else []
    def _replace_index(m):
        idx = int(m.group(1))
        return arg_parts[idx] if idx < len(arg_parts) else ""
    text = re.sub(r'\$ARGUMENTS\[(\d+)\]', _replace_index, text)
    text = re.sub(r'\$(\d+)', _replace_index, text)

    return text


def execute_embedded_shells(text: str, shell: str = "bash") -> str:
    """Execute embedded shell commands in skill prompt.
    Supports: `!command` (inline) and ```! command ``` (block)"""
    import subprocess
    import sys

    # Inline: `!command` → output
    def _run_inline(m):
        cmd = m.group(1).strip()
        return _exec_shell(cmd, shell)

    text = re.sub(r'`!([^`]+)`', _run_inline, text)

    # Block: ```! command\noutput\n```
    def _run_block(m):
        cmd = m.group(1).strip()
        return _exec_shell(cmd, shell)

    text = re.sub(r'```!\s*(.+?)\s*```', _run_block, text, flags=re.DOTALL)

    return text


def _exec_shell(cmd: str, shell: str = "bash") -> str:
    """Execute a shell command safely and return output."""
    import subprocess
    try:
        if shell == "powershell":
            result = subprocess.run(
                ["powershell", "-Command", cmd],
                capture_output=True, text=True, timeout=10
            )
        else:
            result = subprocess.run(
                ["bash", "-c", cmd],
                capture_output=True, text=True, timeout=10
            )
        output = result.stdout.strip()
        if result.stderr.strip():
            output += "\n" + result.stderr.strip()
        return output[:2000]  # Cap output
    except Exception as e:
        return f"[Shell error: {e}]"


def _ensure_list(val) -> list:
    """Ensure value is a list."""
    if isinstance(val, list):
        return val
    if isinstance(val, str):
        # Comma-separated or space-separated
        if "," in val:
            return [v.strip() for v in val.split(",") if v.strip()]
        return [v.strip() for v in val.split() if v.strip()]
    return []


def _ensure_bool(val) -> bool:
    """Ensure value is a boolean."""
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.lower() in ("true", "1", "yes")
    return bool(val)
