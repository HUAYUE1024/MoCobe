"""
Chat API - Robust SSE streaming with proper async handling.
Includes stop/retry functionality for active conversations.
"""
import json
import time
import asyncio
import logging
import traceback
from flask import Blueprint, request, Response, jsonify, stream_with_context

from agents.base import AgentState
from agents.router import agent_router
from memory.manager import memory_manager
from models.base_adapter import ModelMessage
from core.streaming import format_sse_event

logger = logging.getLogger(__name__)
chat_bp = Blueprint("chat", __name__)

# ---- Active conversation tracking (for stop/retry) ----
# Maps conv_id -> {"stop_flag": dict, "event_queue": Queue, "started_at": float}
_active_conversations = {}

def _cleanup_stale_conversations():
    """Remove entries older than 10 minutes."""
    now = time.time()
    stale = [k for k, v in _active_conversations.items()
             if now - v.get("started_at", 0) > 600]
    for k in stale:
        _active_conversations.pop(k, None)


def _run_async(coro):
    """Run an async coroutine safely, creating a new event loop if needed."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # We're inside a running loop (Flask threaded mode), use nest_asyncio or new loop
            raise RuntimeError("running")
        return loop.run_until_complete(coro)
    except RuntimeError:
        new_loop = asyncio.new_event_loop()
        try:
            return new_loop.run_until_complete(coro)
        finally:
            new_loop.close()


@chat_bp.route("/api/chat/send", methods=["POST"])
def send_message():
    """Send a message. Returns SSE stream with events."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data"}), 400

    content = data.get("content", "").strip()
    images = data.get("images", [])
    videos = data.get("videos", [])
    audios = data.get("audios", [])

    if not content and not images and not videos and not audios:
        return jsonify({"error": "Empty message"}), 400

    # Check provider
    from models.registry import model_registry
    if not model_registry.list_providers():
        return jsonify({"error": "No model provider configured"}), 400

    # Cleanup stale entries before processing new request
    _cleanup_stale_conversations()

    # Get current user
    user_id = 0
    try:
        from api.auth import get_current_user
        user = get_current_user()
        if user:
            user_id = user.id
    except Exception:
        pass

    conv_id = data.get("conversation_id")
    agent_name = data.get("agent")
    model = data.get("model")
    provider = data.get("provider")
    auto_route = data.get("auto_route", True)

    # Get or create conversation
    if conv_id:
        conv = memory_manager.get_conversation(conv_id)
        if not conv:
            conv = memory_manager.create_conversation(title=content[:50] or "New", user_id=user_id)
    else:
        conv = memory_manager.create_conversation(title=content[:50] or "New", user_id=user_id)

    # Set workspace (per-user + per-conversation)
    try:
        from plugins.workspace.ops import set_workspace
        set_workspace(conv.id, user_id=user_id)
    except Exception as e:
        logger.warning(f"Workspace setup failed: {e}")

    # Save user message
    user_msg = ModelMessage(
        role="user", content=content,
        images=images or None, videos=videos or None, audios=audios or None,
    )
    memory_manager.add_message(conv.id, user_msg)

    # Get context
    context = memory_manager.get_context_messages(conv.id)
    state = AgentState(messages=context[:-1])

    # ---- Shared state between generator and stop endpoint ----
    # Must be created BEFORE generate() so stop endpoint can find it
    import queue
    _event_queue = queue.Queue()
    _stop_flag = {"stop": False}
    _agent_saved = [False]

    # Register as active conversation IMMEDIATELY (before generator starts)
    _active_conversations[conv.id] = {
        "stop_flag": _stop_flag,
        "event_queue": _event_queue,
        "started_at": time.time(),
    }

    async def run_agent():
        """Run agent in background. Always saves result to DB."""
        final = ""
        try:
            async for event in agent_router.dispatch_stream(
                user_input=content,
                agent_name=agent_name,
                model=model,
                provider=provider,
                state=state,
                images=images or None,
                auto_route=auto_route,
            ):
                # Check stop flag — injected by stop endpoint
                if _stop_flag["stop"]:
                    _event_queue.put({"type": "content", "content": "\n\n*[回复已中断]*"})
                    final += "\n\n*[回复已中断]*"
                    break
                if event.get("type") == "content":
                    final += event.get("content", "")
                elif event.get("type") == "done":
                    final = event.get("answer", final)
                _event_queue.put(event)
        except Exception as e:
            logger.error(f"Agent error: {e}\n{traceback.format_exc()}")
            _event_queue.put({"type": "error", "error": str(e)})
        finally:
            # ALWAYS save result to DB, even if SSE disconnected
            if final:
                try:
                    memory_manager.add_message(conv.id, ModelMessage(role="assistant", content=final))
                    _agent_saved[0] = True
                    logger.info(f"Saved answer for {conv.id}: {final[:80]}")
                except Exception as e:
                    logger.error(f"Failed to save answer: {e}")
            _event_queue.put(None)  # Sentinel: done

    # Start agent in a background thread
    import threading
    agent_thread = threading.Thread(target=lambda: asyncio.run(run_agent()), daemon=True)
    agent_thread.start()

    def generate():
        """SSE generator - forwards events from agent thread to client."""
        yield format_sse_event("conversation", {"id": conv.id, "title": conv.title})

        final_answer = ""
        timeout = 300
        start = time.time()

        while True:
            if time.time() - start > timeout:
                yield format_sse_event("error", {"error": "Timeout"})
                break

            try:
                event = _event_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            if event is None:
                break

            etype = event.get("type", "")

            try:
                if etype == "routing":
                    yield format_sse_event("routing", event)
                elif etype == "content":
                    final_answer += event.get("content", "")
                    yield format_sse_event("content", {"content": event.get("content", "")})
                elif etype == "tool_call":
                    yield format_sse_event("tool_call", event)
                elif etype == "tool_result":
                    yield format_sse_event("tool_result", event)
                elif etype == "thinking":
                    yield format_sse_event("thinking", event)
                elif etype == "question":
                    # Agent is asking the user a question with options
                    yield format_sse_event("question", {
                        "question": event.get("question", ""),
                        "options": event.get("options", []),
                        "allow_custom": event.get("allow_custom", True),
                    })
                elif etype == "error":
                    yield format_sse_event("error", event)
                elif etype == "done":
                    final_answer = event.get("answer", final_answer)
                    done_event = {"answer": final_answer, "conversation_id": conv.id}
                    if "metrics" in event:
                        done_event["metrics"] = event["metrics"]
                    yield format_sse_event("done", done_event)
            except Exception as e:
                logger.error(f"SSE yield error: {e}")
                yield format_sse_event("error", {"error": str(e)})

        # Only save if agent thread didn't already
        if final_answer and not _agent_saved[0]:
            try:
                memory_manager.add_message(conv.id, ModelMessage(role="assistant", content=final_answer))
                logger.info(f"Saved answer (fallback) for {conv.id}: {final_answer[:80]}")
            except Exception as e:
                logger.error(f"Failed to save answer (fallback): {e}")

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@chat_bp.route("/api/chat/answer/<conv_id>", methods=["POST"])
def submit_answer(conv_id):
    """Submit user's answer to a question from the agent."""
    data = request.get_json()
    if not data or "answer" not in data:
        return jsonify({"error": "No answer provided"}), 400
    from agents.base import BaseAgent
    BaseAgent.submit_answer(conv_id, data["answer"])
    return jsonify({"success": True})


@chat_bp.route("/api/chat/stop/<conv_id>", methods=["POST"])
def stop_generation(conv_id):
    """Stop an active generation for a conversation."""
    active = _active_conversations.get(conv_id)
    if active:
        active["stop_flag"]["stop"] = True
        logger.info(f"Stop requested for {conv_id}")
        return jsonify({"success": True, "message": "Stop signal sent"})
    # Not active — might have already finished
    return jsonify({"success": False, "message": "No active generation (may have already completed)"}), 200


@chat_bp.route("/api/chat/retry/<conv_id>", methods=["POST"])
def retry_last(conv_id):
    """Retry: delete the last assistant message and re-send the last user message."""
    conv = memory_manager.get_conversation(conv_id)
    if not conv:
        return jsonify({"error": "Not found"}), 404

    # Find and remove the last assistant message
    if conv.messages and conv.messages[-1].role == "assistant":
        last_assistant = conv.messages.pop()
        # Also remove from DB
        try:
            memory_manager.conn.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY timestamp DESC LIMIT 1",
                (conv_id,)
            )
            memory_manager.conn.commit()
        except Exception as e:
            logger.warning(f"Failed to delete last assistant message: {e}")

    # Find the last user message
    last_user_content = ""
    for m in reversed(conv.messages):
        if m.role == "user" and m.content:
            last_user_content = m.content
            break

    if not last_user_content:
        return jsonify({"error": "No user message to retry"}), 400

    # Return the last user message so the frontend can re-send it
    return jsonify({
        "success": True,
        "content": last_user_content,
        "conversation_id": conv_id,
    })


@chat_bp.route("/api/chat/clear-all", methods=["POST"])
def clear_all():
    """Delete ALL conversations and workspace files for current user."""
    user_id = 0
    try:
        from api.auth import get_current_user
        user = get_current_user()
        if user:
            user_id = user.id
    except Exception:
        pass
    result = memory_manager.clear_all(user_id=user_id)
    logger.info(f"Cleared all for user {user_id}: {result}")
    return jsonify({"success": True, **result})


@chat_bp.route("/api/chat/logs", methods=["GET"])
def list_session_logs():
    """List recent agent session logs."""
    try:
        from core.session_logger import get_experience_summary
        logs = get_experience_summary(limit=20)
        return jsonify({"logs": logs})
    except Exception as e:
        return jsonify({"logs": [], "error": str(e)})


@chat_bp.route("/api/chat/sessions", methods=["GET"])
def list_sessions():
    user_id = 0
    try:
        from api.auth import get_current_user
        user = get_current_user()
        if user:
            user_id = user.id
    except Exception:
        pass
    return jsonify({"sessions": memory_manager.list_conversations(user_id=user_id)})


@chat_bp.route("/api/chat/history/<conv_id>", methods=["GET"])
def get_history(conv_id):
    conv = memory_manager.get_conversation(conv_id)
    if not conv:
        return jsonify({"error": "Not found"}), 404
    return jsonify({
        "id": conv.id, "title": conv.title, "agent_name": conv.agent_name,
        "messages": [{"role": m.role, "content": m.content, "tool_calls": m.tool_calls, "timestamp": time.time()} for m in conv.messages],
    })


@chat_bp.route("/api/chat/session/<conv_id>", methods=["DELETE"])
def delete_session(conv_id):
    if memory_manager.delete_conversation(conv_id):
        return jsonify({"success": True})
    return jsonify({"error": "Not found"}), 404


@chat_bp.route("/api/chat/session/<conv_id>/rename", methods=["POST"])
def rename_session(conv_id):
    data = request.get_json()
    if memory_manager.rename_conversation(conv_id, data.get("title", "")):
        return jsonify({"success": True})
    return jsonify({"error": "Not found"}), 404


@chat_bp.route("/api/chat/session/<conv_id>/branch", methods=["POST"])
def branch_session(conv_id):
    """Branch a conversation from a specific message point."""
    data = request.get_json() or {}
    message_index = data.get("message_index", -1)
    title = data.get("title", "")

    new_conv = memory_manager.branch_conversation(conv_id, message_index=message_index, title=title)
    if new_conv:
        return jsonify({"success": True, "id": new_conv.id, "title": new_conv.title})
    return jsonify({"error": "Failed to branch"}), 400


@chat_bp.route("/api/chat/search", methods=["GET"])
def search_conversations():
    q = request.args.get("q", "")
    return jsonify({"results": memory_manager.search_conversations(q) if q else []})
