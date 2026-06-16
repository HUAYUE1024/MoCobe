"""
MoCobe Tools - Built-in tool definitions and registry.
Actual tool implementations live in plugins/ and are hot-loaded.
This module provides the tool registry interface for the agent system.
"""
from core.plugin_system import plugin_registry


def get_all_tools():
    """Get all registered tool schemas (OpenAI function format)."""
    return plugin_registry.get_tools_schemas()


def execute_tool(name: str, **kwargs):
    """Execute a tool by name."""
    return plugin_registry.execute_tool(name, **kwargs)


def list_tools():
    """List all tools with metadata."""
    return plugin_registry.list_plugins(plugin_type="tool")


def reload_tools():
    """Reload all tools from plugins directory."""
    return plugin_registry.scan_and_load(["plugins"], watch=True)
