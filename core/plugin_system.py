"""
MoCobe Plugin System - Dynamic, Hot-Reloadable Plugin Architecture

Every tool, agent, and skill is a plugin. Plugins are discovered from directories,
loaded dynamically, and hot-reloaded when files change. Nothing is hardcoded.
"""
import importlib
import importlib.util
import sys
import os
import hashlib
import logging
import threading
from pathlib import Path
from typing import Any, Callable
from dataclasses import dataclass, field
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from core.timezone import now_ts

logger = logging.getLogger(__name__)


@dataclass
class PluginMeta:
    """Metadata for a registered plugin."""
    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    plugin_type: str = "tool"  # tool | agent | skill
    category: str = "general"
    tags: list[str] = field(default_factory=list)
    enabled: bool = True
    file_path: str = ""
    file_hash: str = ""
    loaded_at: float = 0.0
    dependencies: list[str] = field(default_factory=list)


class PluginBase:
    """Base class for all plugins. Subclass this to create tools, agents, or skills."""

    @classmethod
    def meta(cls) -> PluginMeta:
        """Return plugin metadata. Override this in your plugin."""
        return PluginMeta(name=cls.__name__)

    @classmethod
    def schema(cls) -> dict:
        """Return OpenAI-compatible function schema. Override for tool plugins."""
        return {}

    def execute(self, **kwargs) -> Any:
        """Execute the plugin logic. Override this in your plugin."""
        raise NotImplementedError

    async def execute_async(self, **kwargs) -> Any:
        """Async execute. Override for async-capable plugins."""
        return self.execute(**kwargs)

    def validate_input(self, **kwargs) -> bool:
        """Validate input before execution. Override for custom validation."""
        return True

    def on_load(self):
        """Called when the plugin is loaded. Override for initialization."""
        pass

    def on_unload(self):
        """Called when the plugin is unloaded. Override for cleanup."""
        pass


class PluginRegistry:
    """
    Central registry for all plugins.
    Supports dynamic loading, hot-reload, and type-safe access.
    """

    def __init__(self):
        self._plugins: dict[str, PluginBase] = {}
        self._meta: dict[str, PluginMeta] = {}
        self._classes: dict[str, type] = {}
        self._lock = threading.Lock()
        self._observers: list[Observer] = []
        self._watched_paths: set[str] = set()

    def register(self, plugin_class: type) -> str:
        """Register a plugin class. Returns the plugin name."""
        with self._lock:
            meta = plugin_class.meta()
            instance = plugin_class()
            meta.file_hash = self._compute_hash(meta.file_path) if meta.file_path else ""
            meta.loaded_at = now_ts()

            self._plugins[meta.name] = instance
            self._meta[meta.name] = meta
            self._classes[meta.name] = plugin_class

            try:
                instance.on_load()
            except Exception as e:
                logger.warning(f"Plugin {meta.name} on_load error: {e}")

            logger.info(f"Registered plugin: {meta.name} (type={meta.plugin_type}, category={meta.category})")
            return meta.name

    def unregister(self, name: str):
        """Unregister a plugin by name."""
        with self._lock:
            if name in self._plugins:
                try:
                    self._plugins[name].on_unload()
                except Exception as e:
                    logger.warning(f"Plugin {name} on_unload error: {e}")
                del self._plugins[name]
                del self._meta[name]
                del self._classes[name]
                logger.info(f"Unregistered plugin: {name}")

    def get(self, name: str) -> PluginBase | None:
        """Get a plugin instance by name."""
        return self._plugins.get(name)

    def get_meta(self, name: str) -> PluginMeta | None:
        """Get plugin metadata by name."""
        return self._meta.get(name)

    def list_plugins(self, plugin_type: str = None, category: str = None, enabled_only: bool = True) -> list[PluginMeta]:
        """List all registered plugins, optionally filtered."""
        result = []
        for meta in self._meta.values():
            if enabled_only and not meta.enabled:
                continue
            if plugin_type and meta.plugin_type != plugin_type:
                continue
            if category and meta.category != category:
                continue
            result.append(meta)
        return result

    def get_tools_schemas(self) -> list[dict]:
        """Get OpenAI-compatible function schemas for all tool plugins."""
        schemas = []
        for name, plugin in self._plugins.items():
            meta = self._meta[name]
            if meta.plugin_type == "tool" and meta.enabled:
                schema = plugin.schema()
                if schema:
                    schemas.append(schema)
        return schemas

    def execute_tool(self, name: str, **kwargs) -> Any:
        """Execute a tool plugin by name with error handling."""
        plugin = self.get(name)
        if not plugin:
            return {"error": f"Tool '{name}' not found"}
        meta = self._meta.get(name)
        if meta and not meta.enabled:
            return {"error": f"Tool '{name}' is disabled"}

        try:
            if not plugin.validate_input(**kwargs):
                return {"error": f"Invalid input for tool '{name}'"}
            return plugin.execute(**kwargs)
        except Exception as e:
            logger.error(f"Tool {name} execution error: {e}", exc_info=True)
            return {"error": str(e)}

    def enable(self, name: str):
        """Enable a plugin."""
        if name in self._meta:
            self._meta[name].enabled = True

    def disable(self, name: str):
        """Disable a plugin."""
        if name in self._meta:
            self._meta[name].enabled = False

    def reload(self, name: str) -> bool:
        """Reload a specific plugin from its source file."""
        with self._lock:
            meta = self._meta.get(name)
            if not meta or not meta.file_path:
                return False
            try:
                self.unregister(name)
                self.load_from_file(meta.file_path)
                logger.info(f"Reloaded plugin: {name}")
                return True
            except Exception as e:
                logger.error(f"Failed to reload plugin {name}: {e}")
                return False

    def load_from_file(self, file_path: str) -> list[str]:
        """
        Load all PluginBase subclasses from a Python file.
        Returns list of registered plugin names.
        """
        file_path = os.path.abspath(file_path)
        if not os.path.exists(file_path):
            logger.warning(f"Plugin file not found: {file_path}")
            return []

        registered = []
        try:
            # Create a unique module name from the file path
            module_name = f"_plugin_{hashlib.md5(file_path.encode()).hexdigest()[:12]}"

            # If module already exists, remove it first for reload
            if module_name in sys.modules:
                del sys.modules[module_name]

            spec = importlib.util.spec_from_file_location(module_name, file_path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)

            # Find all PluginBase subclasses in the module
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if (isinstance(attr, type) and issubclass(attr, PluginBase)
                        and attr is not PluginBase):
                    meta = attr.meta()
                    meta.file_path = file_path
                    # Unregister existing if reloading
                    if meta.name in self._plugins:
                        self.unregister(meta.name)
                    self.register(attr)
                    registered.append(meta.name)

        except Exception as e:
            logger.error(f"Failed to load plugin from {file_path}: {e}", exc_info=True)

        return registered

    def load_from_directory(self, directory: str, recursive: bool = True) -> list[str]:
        """
        Scan a directory for Python files containing plugins and load them all.
        Returns list of all registered plugin names.
        """
        directory = os.path.abspath(directory)
        if not os.path.isdir(directory):
            logger.warning(f"Plugin directory not found: {directory}")
            return []

        all_registered = []
        pattern = "**/*.py" if recursive else "*.py"

        for py_file in Path(directory).glob(pattern):
            if py_file.name.startswith("_"):
                continue
            registered = self.load_from_file(str(py_file))
            all_registered.extend(registered)

        logger.info(f"Loaded {len(all_registered)} plugins from {directory}")
        return all_registered

    def watch_directory(self, directory: str, recursive: bool = True):
        """Watch a directory for changes and hot-reload plugins."""
        directory = os.path.abspath(directory)
        if directory in self._watched_paths:
            return

        handler = _PluginFileHandler(self)
        observer = Observer()
        observer.schedule(handler, directory, recursive=recursive)
        observer.daemon = True
        observer.start()

        self._observers.append(observer)
        self._watched_paths.add(directory)
        logger.info(f"Watching plugin directory: {directory}")

    def stop_watching(self):
        """Stop all file watchers."""
        for observer in self._observers:
            observer.stop()
            observer.join(timeout=5)
        self._observers.clear()
        self._watched_paths.clear()

    def scan_and_load(self, directories: list[str], watch: bool = True) -> dict[str, list[str]]:
        """Load plugins from multiple directories and optionally watch them."""
        results = {}
        for directory in directories:
            abs_dir = os.path.abspath(directory)
            if os.path.isdir(abs_dir):
                loaded = self.load_from_directory(abs_dir)
                results[directory] = loaded
                if watch:
                    self.watch_directory(abs_dir)
        return results

    @staticmethod
    def _compute_hash(file_path: str) -> str:
        try:
            with open(file_path, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()
        except Exception:
            return ""

    def to_dict(self) -> dict:
        """Export registry state as dict."""
        return {
            "plugins": {name: {
                "name": meta.name,
                "version": meta.version,
                "description": meta.description,
                "type": meta.plugin_type,
                "category": meta.category,
                "tags": meta.tags,
                "enabled": meta.enabled,
                "file_path": meta.file_path,
                "loaded_at": meta.loaded_at,
            } for name, meta in self._meta.items()},
            "total": len(self._plugins),
            "watched_paths": list(self._watched_paths),
        }


class _PluginFileHandler(FileSystemEventHandler):
    """Watches for .py file changes and triggers plugin reload."""

    def __init__(self, registry: PluginRegistry):
        self.registry = registry
        self._debounce: dict[str, float] = {}

    def on_modified(self, event):
        if event.is_directory or not event.src_path.endswith(".py"):
            return
        self._handle_change(event.src_path)

    def on_created(self, event):
        if event.is_directory or not event.src_path.endswith(".py"):
            return
        self._handle_change(event.src_path)

    def _handle_change(self, path: str):
        # Debounce: ignore changes within 1 second of each other
        now = now_ts()
        if path in self._debounce and now - self._debounce[path] < 1.0:
            return
        self._debounce[path] = now

        logger.info(f"Plugin file changed: {path}, reloading...")
        # Find plugins loaded from this file and reload them
        to_reload = [
            name for name, meta in self.registry._meta.items()
            if meta.file_path == os.path.abspath(path)
        ]
        for name in to_reload:
            self.registry.reload(name)

        # Also try loading new plugins from the file
        if not to_reload:
            self.registry.load_from_file(path)


# Global plugin registry
plugin_registry = PluginRegistry()
