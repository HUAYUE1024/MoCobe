"""
Agents API - Agent management and configuration endpoints.
"""
from flask import Blueprint, request, jsonify

from agents.router import agent_router
from core.plugin_system import plugin_registry

agents_bp = Blueprint("agents", __name__)


@agents_bp.route("/api/agents/list", methods=["GET"])
def list_agents():
    """List all available agents."""
    agents = agent_router.list_agents()
    return jsonify({"agents": agents})


@agents_bp.route("/api/agents/dispatch", methods=["POST"])
def dispatch_agent():
    """Manually dispatch a request to a specific agent."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400

    content = data.get("content", "")
    agent_name = data.get("agent", "code")
    model = data.get("model")
    provider = data.get("provider")

    # Non-streaming dispatch (for quick tasks)
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        state = loop.run_until_complete(
            agent_router.dispatch(
                user_input=content,
                agent_name=agent_name,
                model=model,
                provider=provider,
                auto_route=False,
            )
        )
        return jsonify({
            "answer": state.final_answer,
            "agent": agent_name,
            "iterations": state.iterations,
            "reasoning_trace": [s.to_dict() for s in state.reasoning_trace],
        })
    finally:
        loop.close()


@agents_bp.route("/api/agents/tools", methods=["GET"])
def list_tools():
    """List all available tools/plugins."""
    tools = plugin_registry.list_plugins(plugin_type="tool")
    return jsonify({
        "tools": [
            {
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "tags": t.tags,
                "enabled": t.enabled,
            }
            for t in tools
        ]
    })


@agents_bp.route("/api/agents/tools/<name>/toggle", methods=["POST"])
def toggle_tool(name):
    """Enable or disable a tool."""
    meta = plugin_registry.get_meta(name)
    if not meta:
        return jsonify({"error": "Tool not found"}), 404

    if meta.enabled:
        plugin_registry.disable(name)
    else:
        plugin_registry.enable(name)

    return jsonify({"name": name, "enabled": meta.enabled})


@agents_bp.route("/api/agents/plugins/reload", methods=["POST"])
def reload_plugins():
    """Reload all plugins from directories."""
    from config import config
    dirs = ["plugins"]
    results = plugin_registry.scan_and_load(dirs, watch=True)
    return jsonify({"reloaded": results})
