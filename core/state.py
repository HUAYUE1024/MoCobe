"""
Shared state - Module-level shared state accessible from all dynamically loaded plugins.
"""
from pathlib import Path

# Current workspace path for the active conversation
# Set by chat API before each conversation
# Read by workspace tools during execution
_current_workspace_path: Path = None


def set_workspace(path):
    """Set the current workspace path."""
    global _current_workspace_path
    _current_workspace_path = Path(path) if isinstance(path, str) else path


def get_workspace():
    """Get the current workspace path."""
    return _current_workspace_path
