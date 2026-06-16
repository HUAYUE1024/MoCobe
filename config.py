"""
MoCobe - Central Configuration
All model providers are configured dynamically from the frontend.
No .env needed - everything is managed via the Settings UI.
"""
import os
from pathlib import Path
from dataclasses import dataclass, field

BASE_DIR = Path(__file__).parent


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 5000
    debug: bool = True
    secret_key: str = "mocobe-dev-key-change-in-production"


@dataclass
class ModelProviderConfig:
    name: str
    api_key: str = ""
    api_base_url: str = ""
    default_model: str = ""
    supports_tools: bool = True
    supports_vision: bool = False
    supports_audio: bool = False
    supports_video: bool = False
    supports_streaming: bool = True


@dataclass
class AgentConfig:
    max_iterations: int = 15
    timeout: int = 120
    enable_planning: bool = True
    enable_self_correction: bool = True
    max_retries: int = 3


@dataclass
class MemoryConfig:
    db_path: str = "data/memory.db"
    max_context_tokens: int = 128000
    summary_threshold: float = 0.7
    short_term_window: int = 50
    long_term_top_k: int = 10


@dataclass
class ToolConfig:
    code_execution_timeout: int = 30
    enable_network_tools: bool = True
    enable_file_tools: bool = True
    allowed_file_paths: list = field(default_factory=lambda: ["./data", "./workspace"])
    plugins_dir: str = "plugins"


@dataclass
class SafetyConfig:
    max_input_length: int = 100000
    enable_content_filter: bool = True
    sandbox_code_execution: bool = True


class AppConfig:
    """Application-wide configuration singleton. Providers are fully dynamic."""

    def __init__(self):
        self.server = ServerConfig(
            host=os.getenv("HOST", "0.0.0.0"),
            port=int(os.getenv("PORT", "5000")),
            debug=os.getenv("DEBUG", "true").lower() == "true",
            secret_key=os.getenv("SECRET_KEY", "mocobe-dev-key-change-in-production"),
        )

        self.agent = AgentConfig(
            max_iterations=int(os.getenv("MAX_AGENT_ITERATIONS", "15")),
            timeout=int(os.getenv("AGENT_TIMEOUT", "120")),
        )

        self.memory = MemoryConfig(
            db_path=os.getenv("MEMORY_DB_PATH", "data/memory.db"),
            max_context_tokens=int(os.getenv("MAX_CONTEXT_TOKENS", "128000")),
            summary_threshold=float(os.getenv("SUMMARY_THRESHOLD", "0.7")),
        )

        self.tool = ToolConfig(
            code_execution_timeout=int(os.getenv("CODE_EXECUTION_TIMEOUT", "30")),
            enable_network_tools=os.getenv("ENABLE_NETWORK_TOOLS", "true").lower() == "true",
            enable_file_tools=os.getenv("ENABLE_FILE_TOOLS", "true").lower() == "true",
            allowed_file_paths=os.getenv("ALLOWED_FILE_PATHS", "./data,./workspace").split(","),
        )

        self.safety = SafetyConfig(
            max_input_length=int(os.getenv("MAX_INPUT_LENGTH", "100000")),
            enable_content_filter=os.getenv("ENABLE_CONTENT_FILTER", "true").lower() == "true",
        )

        # Providers are fully dynamic - loaded from saved config or added via frontend
        self.providers: dict[str, ModelProviderConfig] = {}
        self._load_saved_providers()

    def _load_saved_providers(self):
        """Load providers from saved config file (created by frontend)."""
        config_file = BASE_DIR / "data" / "providers.json"
        if config_file.exists():
            try:
                import json
                with open(config_file, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                for name, data in saved.items():
                    self.providers[name] = ModelProviderConfig(
                        name=name,
                        api_key=data.get("api_key", ""),
                        api_base_url=data.get("api_base_url", ""),
                        default_model=data.get("default_model", ""),
                        supports_tools=data.get("supports_tools", True),
                        supports_vision=data.get("supports_vision", False),
                        supports_audio=data.get("supports_audio", False),
                        supports_video=data.get("supports_video", False),
                    )
            except Exception:
                pass

        # No env fallback - all providers are configured via frontend Settings page

    def save_providers(self):
        """Persist provider config to disk."""
        import json
        config_file = BASE_DIR / "data" / "providers.json"
        config_file.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        for name, p in self.providers.items():
            data[name] = {
                "api_key": p.api_key,
                "api_base_url": p.api_base_url,
                "default_model": p.default_model,
                "supports_tools": p.supports_tools,
                "supports_vision": p.supports_vision,
                "supports_audio": p.supports_audio,
                "supports_video": p.supports_video,
            }
        with open(config_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def get_provider(self, name: str) -> ModelProviderConfig | None:
        return self.providers.get(name)

    def update_provider(self, name: str, data: dict):
        """Dynamically add or update a model provider at runtime."""
        if name in self.providers:
            for k, v in data.items():
                if hasattr(self.providers[name], k):
                    setattr(self.providers[name], k, v)
        else:
            self.providers[name] = ModelProviderConfig(name=name, **data)
        self.save_providers()

    def remove_provider(self, name: str):
        """Remove a provider."""
        if name in self.providers:
            del self.providers[name]
            self.save_providers()

    def to_dict(self) -> dict:
        return {
            "server": {"host": self.server.host, "port": self.server.port, "debug": self.server.debug},
            "providers": {k: {
                "name": v.name,
                "default_model": v.default_model,
                "supports_tools": v.supports_tools,
                "supports_vision": v.supports_vision,
                "supports_audio": v.supports_audio,
                "supports_video": v.supports_video,
            } for k, v in self.providers.items()},
            "agent": {"max_iterations": self.agent.max_iterations, "timeout": self.agent.timeout},
            "memory": {"max_context_tokens": self.memory.max_context_tokens, "summary_threshold": self.memory.summary_threshold},
            "parameters": self._load_parameters(),
        }

    def _load_parameters(self) -> dict:
        """Load saved model parameters from disk."""
        import json
        params_file = BASE_DIR / "data" / "parameters.json"
        if params_file.exists():
            try:
                with open(params_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {"temperature": 0.7, "max_tokens": 4096}

    def update_parameters(self, params: dict):
        """Save model parameters to disk."""
        import json
        params_file = BASE_DIR / "data" / "parameters.json"
        params_file.parent.mkdir(parents=True, exist_ok=True)
        current = self._load_parameters()
        current.update(params)
        with open(params_file, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)

    def get_parameters(self) -> dict:
        """Get current model parameters."""
        return self._load_parameters()


# Global config instance
config = AppConfig()
