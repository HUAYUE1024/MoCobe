"""
MoCobe - Intelligent Agent System
Main Flask application entry point.
"""
import os
import sys
import logging
import asyncio
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from flask import Flask, send_from_directory, jsonify
from flask_cors import CORS
from flask_socketio import SocketIO

from config import config

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def create_app() -> Flask:
    """Create and configure the Flask application."""
    app = Flask(
        __name__,
        static_folder="static",
        static_url_path="/static",
    )
    app.secret_key = config.server.secret_key
    CORS(app, resources={r"/api/*": {"origins": "*"}})

    # Register blueprints
    from api.chat import chat_bp
    from api.agents import agents_bp
    from api.models import models_bp
    from api.skills import skills_bp
    from api.workspace import workspace_bp
    from api.auth import auth_bp

    app.register_blueprint(chat_bp)
    app.register_blueprint(agents_bp)
    app.register_blueprint(models_bp)
    app.register_blueprint(skills_bp)
    app.register_blueprint(workspace_bp)
    app.register_blueprint(auth_bp)

    # No-cache for HTML/JS/CSS
    @app.after_request
    def no_cache(response):
        if response.mimetype in ('text/html', 'application/javascript', 'text/css'):
            response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
        return response

    # Static files
    @app.route("/static/<path:filename>")
    def serve_static(filename):
        return send_from_directory("static", filename)

    # Main page (with optional auth check)
    @app.route("/")
    def index():
        return send_from_directory("static", "index.html")

    # Login page
    @app.route("/login")
    def login_page():
        return send_from_directory("static/pages", "login.html")

    # Sub-pages
    @app.route("/pages/<path:filename>")
    def serve_page(filename):
        return send_from_directory("static/pages", filename)

    # Health check
    @app.route("/api/health")
    def health():
        return jsonify({
            "status": "ok",
            "version": "1.0.0",
            "providers": list(config.providers.keys()),
        })

    # Config endpoint
    @app.route("/api/config", methods=["GET"])
    def get_config():
        return jsonify(config.to_dict())

    # Error handlers
    @app.errorhandler(404)
    def not_found(e):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(500)
    def server_error(e):
        return jsonify({"error": "Internal server error"}), 500

    return app


def initialize_system():
    """Initialize all system components."""
    logger.info("Initializing MoCobe system...")

    # 1. Initialize model registry
    from models.registry import model_registry
    model_registry.initialize()

    # 2. Load plugins dynamically (load first, then watch to avoid race condition)
    from core.plugin_system import plugin_registry
    plugin_dirs = [
        os.path.join(os.path.dirname(__file__), "plugins"),
    ]
    results = plugin_registry.scan_and_load(plugin_dirs, watch=False)
    for directory, loaded in results.items():
        logger.info(f"Loaded {len(loaded)} plugins from {directory}: {loaded}")
    # Start watching AFTER all plugins are loaded (prevents watchdog from triggering partial reloads)
    for d in plugin_dirs:
        plugin_registry.watch_directory(os.path.abspath(d))

    # 3. Initialize memory manager
    from memory.manager import memory_manager
    logger.info(f"Memory manager initialized (db: {config.memory.db_path})")

    # 4. Initialize skill manager
    from skills.manager import skill_manager
    logger.info(f"Skill manager initialized ({len(skill_manager.list_skills())} skills)")

    # 4. Initialize agent router
    from agents.router import agent_router
    logger.info(f"Agent router initialized with agents: {[a['name'] for a in agent_router.list_agents()]}")

    logger.info("MoCobe system initialized successfully!")
    return model_registry, plugin_registry, memory_manager, agent_router


def main():
    """Main entry point."""
    app = create_app()

    # Initialize system components
    initialize_system()

    # Start server
    host = config.server.host
    port = config.server.port
    debug = config.server.debug

    logger.info(f"Starting MoCobe server on {host}:{port} (debug={debug})")
    logger.info(f"Open http://localhost:{port} in your browser")

    # CRITICAL: disable reloader so watchdog doesn't restart when AI writes workspace files
    try:
        socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")
        socketio.run(app, host=host, port=port, debug=debug, use_reloader=False, allow_unsafe_werkzeug=True)
    except Exception:
        app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    main()
