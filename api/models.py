"""
Models API - Dynamic model provider management.
All provider configuration is done through the frontend.
"""
from flask import Blueprint, request, jsonify

from config import config
from models.registry import model_registry
from models.base_adapter import ModelMessage

models_bp = Blueprint("models", __name__)


@models_bp.route("/api/models/list", methods=["GET"])
def list_models():
    """List all configured model providers."""
    providers = model_registry.list_providers()
    return jsonify({"providers": providers, "total": len(providers)})


@models_bp.route("/api/models/parameters", methods=["POST"])
def save_parameters():
    """Save global model parameters (temperature, max_tokens)."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400

    temperature = data.get("temperature", 0.7)
    max_tokens = data.get("max_tokens", 4096)

    temperature = max(0.0, min(2.0, float(temperature)))
    max_tokens = max(256, min(16384, int(max_tokens)))

    config.update_parameters({
        "temperature": temperature,
        "max_tokens": max_tokens,
    })

    return jsonify({"success": True, "temperature": temperature, "max_tokens": max_tokens})


@models_bp.route("/api/models/config", methods=["POST"])
def configure_model():
    """Add or update a model provider. All fields from frontend."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400

    name = data.get("name", "").strip()
    if not name:
        return jsonify({"error": "Provider name required"}), 400

    # Update config (persists to disk)
    config.update_provider(name, {
        "api_key": data.get("api_key", ""),
        "api_base_url": data.get("api_base_url", ""),
        "default_model": data.get("default_model", ""),
        "supports_tools": data.get("supports_tools", True),
        "supports_vision": data.get("supports_vision", False),
        "supports_audio": data.get("supports_audio", False),
        "supports_video": data.get("supports_video", False),
    })

    # Re-register adapter
    provider_config = config.get_provider(name)
    if provider_config:
        model_registry.register_provider(name, provider_config)

    return jsonify({"success": True, "provider": name})


@models_bp.route("/api/models/<name>", methods=["DELETE"])
def remove_model(name):
    """Remove a model provider."""
    config.remove_provider(name)
    model_registry.unregister_provider(name)
    return jsonify({"success": True})


@models_bp.route("/api/models/<name>/test", methods=["POST"])
def test_model(name):
    """Test a model provider with a simple request."""
    adapter = model_registry.get_adapter(name)
    if not adapter:
        return jsonify({"error": f"Provider '{name}' not found. Please configure it first."}), 404

    try:
        response = adapter.chat(
            messages=[ModelMessage(role="user", content="Say 'Hello, I am working!' in one sentence.")],
            max_tokens=50,
        )
        return jsonify({
            "success": True,
            "response": response.content,
            "model": response.model,
            "usage": response.usage,
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@models_bp.route("/api/models/test-multimodal", methods=["POST"])
def test_multimodal():
    """Test multimodal capability with an image URL."""
    data = request.get_json()
    provider = data.get("provider", "")
    image_url = data.get("image_url", "")

    adapter = model_registry.get_adapter(provider)
    if not adapter:
        return jsonify({"error": "Provider not found"}), 404

    try:
        msg = ModelMessage(
            role="user",
            content="Describe this image briefly.",
            images=[image_url] if image_url else None,
        )
        response = adapter.chat(messages=[msg], max_tokens=200)
        return jsonify({"success": True, "response": response.content})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500
