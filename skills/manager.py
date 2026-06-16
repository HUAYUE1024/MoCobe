"""
Skill Manager — Loads, validates, and manages skills.

Supports two formats:
  1. NEW: SKILL.md with YAML frontmatter
     skills/my-skill/SKILL.md
     skills/my-skill/files/template.py
  2. OLD: skill.json + prompt.md (legacy, still supported)
     skills/my-skill/skill.json
     skills/my-skill/prompt.md
"""
import os
import json
import shutil
import zipfile
import logging
from pathlib import Path
from dataclasses import dataclass, field

from config import BASE_DIR
from core.timezone import now_ts
from skills.skill_parser import (
    SkillManifest, parse_skill_file, parse_skill_content,
    substitute_variables, execute_embedded_shells
)

logger = logging.getLogger(__name__)

SKILLS_DIR = BASE_DIR / "data" / "skills"


class SkillManager:
    """Manages skill installation, loading, and execution."""

    def __init__(self, skills_dir: str = None):
        self.skills_dir = Path(skills_dir or SKILLS_DIR)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self._skills: dict[str, SkillManifest] = {}
        self._load_installed_skills()

    def _load_installed_skills(self):
        """Load all installed skills. Supports both SKILL.md and skill.json formats."""
        for skill_dir in self.skills_dir.iterdir():
            if not skill_dir.is_dir():
                continue
            try:
                skill = self._load_skill(skill_dir)
                if skill:
                    self._skills[skill.name] = skill
            except Exception as e:
                logger.error(f"Failed to load skill from {skill_dir}: {e}")

        logger.info(f"Loaded {len(self._skills)} skills: {list(self._skills.keys())}")

    def _load_skill(self, skill_dir: Path) -> SkillManifest | None:
        """Load a skill from its directory. Tries SKILL.md first, then skill.json."""
        skill_md = skill_dir / "SKILL.md"
        legacy_json = skill_dir / "skill.json"
        legacy_prompt = skill_dir / "prompt.md"

        # --- NEW FORMAT: SKILL.md with YAML frontmatter ---
        if skill_md.exists():
            manifest = parse_skill_file(str(skill_md))

            # Load template files
            files_dir = skill_dir / "files"
            if files_dir.exists():
                manifest.has_files = True
                manifest.file_count = sum(1 for f in files_dir.rglob("*") if f.is_file())

            # Derive name from directory if missing
            if not manifest.name:
                manifest.name = skill_dir.name

            return manifest

        # --- OLD FORMAT: skill.json + prompt.md ---
        if legacy_json.exists():
            with open(legacy_json, "r", encoding="utf-8") as f:
                data = json.load(f)

            manifest = SkillManifest(
                name=data.get("name", skill_dir.name),
                description=data.get("description", ""),
                version=data.get("version", "1.0.0"),
                category=data.get("category", "general"),
                tags=data.get("tags", []),
                enabled=data.get("enabled", True),
            )

            # Load prompt.md
            if legacy_prompt.exists():
                manifest.prompt_body = legacy_prompt.read_text(encoding="utf-8")

            # Load template files
            files_dir = skill_dir / "files"
            if files_dir.exists():
                manifest.has_files = True
                manifest.file_count = sum(1 for f in files_dir.rglob("*") if f.is_file())

            return manifest

        # --- NO MANIFEST: auto-generate from directory ---
        # Check if there are any .md files
        md_files = list(skill_dir.glob("*.md"))
        if md_files:
            content = ""
            for f in md_files:
                content += f.read_text(encoding="utf-8") + "\n\n"
            manifest = parse_skill_content(content, str(skill_dir / md_files[0]))
            if not manifest.name:
                manifest.name = skill_dir.name
            return manifest

        return None

    def get_skill_prompt(self) -> str:
        """Get combined system prompt from all enabled skills."""
        prompts = []
        for skill in self._skills.values():
            if skill.enabled and skill.prompt_body:
                header = f"[Skill: {skill.name}]"
                if skill.when_to_use:
                    header += f" Use when: {skill.when_to_use}"
                prompts.append(f"{header}\n{skill.prompt_body}")
        return "\n\n".join(prompts)

    def get_skill_prompt_for(self, skill_name: str, args: str = "") -> str:
        """Get the full prompt for a specific skill, with variable substitution."""
        skill = self._skills.get(skill_name)
        if not skill or not skill.prompt_body:
            return ""

        text = skill.prompt_body
        skill_dir = str(self.skills_dir / skill_name)

        # Variable substitution
        text = substitute_variables(text, args=args, skill_dir=skill_dir)

        # Shell execution in prompts
        text = execute_embedded_shells(text, shell=skill.shell)

        # Prepend context header
        header = f"Base directory for this skill: {skill_dir}\n\n"
        return header + text

    def get_skill_tools(self) -> list[dict]:
        """Get all tool schemas from enabled skills."""
        tools = []
        for skill in self._skills.values():
            if skill.enabled and hasattr(skill, 'tools') and skill.tools:
                tools.extend(skill.tools)
        return tools

    def get_skill_knowledge(self, query: str = None) -> list[str]:
        """Get knowledge content from enabled skills."""
        knowledge = []
        for skill in self._skills.values():
            if not skill.enabled:
                continue
            # Load knowledge from knowledge/ directory
            skill_dir = self.skills_dir / skill.name
            knowledge_dir = skill_dir / "knowledge"
            if knowledge_dir.exists():
                for kf in knowledge_dir.iterdir():
                    if kf.is_file():
                        try:
                            content = kf.read_text(encoding="utf-8")
                            if query is None or query.lower() in content.lower():
                                knowledge.append(content)
                        except Exception:
                            pass
        return knowledge

    def _save_manifest(self, skill):
        """Save skill back to disk as SKILL.md with frontmatter."""
        skill_dir = self.skills_dir / skill.name
        skill_dir.mkdir(parents=True, exist_ok=True)

        # Build YAML frontmatter
        lines = ["---"]
        lines.append(f"name: {skill.name}")
        if skill.description:
            lines.append(f"description: {skill.description}")
        if skill.version:
            lines.append(f'version: "{skill.version}"')
        if skill.category:
            lines.append(f"category: {skill.category}")
        if skill.tags:
            lines.append(f"tags: {', '.join(skill.tags)}")
        if skill.allowed_tools:
            lines.append(f"allowed-tools: {', '.join(skill.allowed_tools)}")
        if skill.model:
            lines.append(f"model: {skill.model}")
        if skill.effort:
            lines.append(f"effort: {skill.effort}")
        if skill.when_to_use:
            lines.append(f"when_to_use: {skill.when_to_use}")
        lines.append(f"enabled: {'true' if skill.enabled else 'false'}")
        lines.append("---")
        lines.append("")

        # Add prompt body
        if skill.prompt_body:
            lines.append(skill.prompt_body)

        (skill_dir / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")

    def get_allowed_tools(self, skill_name: str) -> list[str]:
        """Get tools auto-allowed when a skill is active."""
        skill = self._skills.get(skill_name)
        if not skill:
            return []
        return skill.allowed_tools

    def get_model_override(self, skill_name: str) -> str | None:
        """Get model override for a skill, if any."""
        skill = self._skills.get(skill_name)
        if not skill or not skill.model:
            return None
        return skill.model

    def get_effort_override(self, skill_name: str) -> str | None:
        """Get effort level override for a skill."""
        skill = self._skills.get(skill_name)
        if not skill or not skill.effort:
            return None
        return skill.effort

    def list_skills(self, category: str = None, enabled_only: bool = True) -> list[dict]:
        """List all installed skills."""
        result = []
        for skill in self._skills.values():
            if enabled_only and not skill.enabled:
                continue
            if category and skill.category != category:
                continue
            result.append(skill.to_dict())
        return result

    def get_skill(self, name: str) -> SkillManifest | None:
        return self._skills.get(name)

    def deploy_skill_files(self, name: str, workspace_path: str = None) -> list[str]:
        """Deploy a skill's template files into the workspace."""
        skill = self._skills.get(name)
        if not skill:
            return []

        skill_dir = self.skills_dir / name / "files"
        if not skill_dir.exists():
            return []

        deployed = []
        for rel_path in [f for f in skill_dir.rglob("*") if f.is_file()]:
            rel = str(rel_path.relative_to(skill_dir))
            src = skill_dir / rel
            if workspace_path:
                dst = Path(workspace_path) / rel
            else:
                from core.state import get_workspace
                ws = get_workspace()
                if not ws:
                    continue
                dst = ws / rel

            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src), str(dst))
            deployed.append(rel)

        return deployed

    def install_skill(self, source_path: str, name: str = None) -> SkillManifest:
        """Install a skill from a zip file or directory."""
        source = Path(source_path)
        if source.suffix == ".zip":
            return self._install_from_zip(source, name)
        elif source.is_dir():
            return self._install_from_directory(source, name)
        else:
            raise ValueError(f"Unsupported skill source: {source}")

    def _install_from_zip(self, zip_path: Path, name: str = None) -> SkillManifest:
        """Install a skill from a zip archive."""
        with zipfile.ZipFile(zip_path, "r") as zf:
            file_list = [info.filename for info in zf.infolist() if not info.filename.endswith('/')]

            # Try to find SKILL.md or skill.json
            manifest_name = None
            for f in file_list:
                if f.endswith("SKILL.md") or f.endswith("skill.json"):
                    manifest_name = f
                    break

            # Determine skill name
            if manifest_name:
                if manifest_name.endswith("SKILL.md"):
                    with zf.open(manifest_name) as f:
                        content = f.read().decode("utf-8")
                    parsed = parse_skill_content(content)
                    skill_name = name or parsed.name or zip_path.stem.replace(" ", "-").lower()
                else:
                    with zf.open(manifest_name) as f:
                        data = json.load(f)
                    skill_name = name or data.get("name", zip_path.stem)
            else:
                skill_name = name or zip_path.stem.replace(" ", "-").lower()

            skill_dir = self.skills_dir / skill_name

            # Remove existing skill
            if skill_dir.exists():
                self._safe_rmtree(skill_dir)

            # Extract
            zf.extractall(skill_dir)

            # Flatten single subdirectory
            contents = list(skill_dir.iterdir())
            if len(contents) == 1 and contents[0].is_dir():
                inner = contents[0]
                for item in inner.iterdir():
                    shutil.move(str(item), str(skill_dir / item.name))
                inner.rmdir()

            # Auto-generate SKILL.md if missing
            if not (skill_dir / "SKILL.md").exists() and not (skill_dir / "skill.json").exists():
                # Generate from markdown files
                md_files = list(skill_dir.glob("*.md"))
                body = ""
                for mf in md_files:
                    body += mf.read_text(encoding="utf-8") + "\n\n"

                skill_md = skill_dir / "SKILL.md"
                skill_md.write_text(
                    f"---\nname: {skill_name}\ndescription: Imported skill: {skill_name}\n"
                    f"category: general\nenabled: true\n---\n\n{body.strip()}\n",
                    encoding="utf-8"
                )

        skill = self._load_skill(skill_dir)
        if skill:
            skill.installed_at = now_ts()
            skill.updated_at = now_ts()
            self._skills[skill.name] = skill
            logger.info(f"Installed skill: {skill.name}")

        return skill

    def _install_from_directory(self, source_dir: Path, name: str = None) -> SkillManifest:
        """Install a skill from a directory."""
        skill_md = source_dir / "SKILL.md"
        legacy_json = source_dir / "skill.json"
        if not skill_md.exists() and not legacy_json.exists():
            raise ValueError("Invalid skill directory: missing SKILL.md or skill.json")

        skill_name = name or source_dir.name
        skill_dir = self.skills_dir / skill_name
        if skill_dir.exists():
            self._safe_rmtree(skill_dir)
        shutil.copytree(source_dir, skill_dir)

        skill = self._load_skill(skill_dir)
        if skill:
            skill.installed_at = now_ts()
            skill.updated_at = now_ts()
            self._skills[skill.name] = skill
            logger.info(f"Installed skill: {skill.name}")
        return skill

    def _safe_rmtree(self, path: Path):
        """Remove directory tree, handling Windows file-locking."""
        import time
        for attempt in range(5):
            try:
                shutil.rmtree(path)
                return True
            except PermissionError:
                time.sleep(0.3)
            except Exception as e:
                logger.warning(f"rmtree error: {e}")
                return False
        logger.warning(f"Could not remove {path} after retries")
        return False

    def uninstall_skill(self, name: str) -> bool:
        if name not in self._skills:
            return False
        skill_dir = self.skills_dir / name
        if skill_dir.exists():
            self._safe_rmtree(skill_dir)
        del self._skills[name]
        return True

    def enable_skill(self, name: str) -> bool:
        if name in self._skills:
            self._skills[name].enabled = True
            return True
        return False

    def disable_skill(self, name: str) -> bool:
        if name in self._skills:
            self._skills[name].enabled = False
            return True
        return False

    def create_skill(self, name: str, description: str = "", **kwargs) -> SkillManifest:
        """Create a new skill with SKILL.md format."""
        skill_dir = self.skills_dir / name
        skill_dir.mkdir(parents=True, exist_ok=True)

        manifest = SkillManifest(
            name=name,
            description=description,
            installed_at=now_ts(),
            updated_at=now_ts(),
            **{k: v for k, v in kwargs.items() if k in SkillManifest.__dataclass_fields__ and v}
        )

        # Write SKILL.md with frontmatter
        fm_lines = ["---"]
        fm_lines.append(f"name: {name}")
        fm_lines.append(f"description: {description}")
        if manifest.category:
            fm_lines.append(f"category: {manifest.category}")
        if manifest.tags:
            fm_lines.append(f"tags: {', '.join(manifest.tags)}")
        if manifest.when_to_use:
            fm_lines.append(f"when_to_use: {manifest.when_to_use}")
        fm_lines.append(f"enabled: true")
        fm_lines.append("---")
        fm_lines.append("")
        fm_lines.append(kwargs.get("system_prompt", f"# {name}\n\nSkill prompt goes here."))

        (skill_dir / "SKILL.md").write_text("\n".join(fm_lines), encoding="utf-8")

        # Create supporting directories
        (skill_dir / "files").mkdir(exist_ok=True)
        (skill_dir / "knowledge").mkdir(exist_ok=True)

        self._skills[name] = manifest
        logger.info(f"Created skill: {name}")
        return manifest

    def export_skill(self, name: str, output_path: str = None) -> str:
        skill = self._skills.get(name)
        if not skill:
            raise ValueError(f"Skill not found: {name}")
        skill_dir = self.skills_dir / name
        if not skill_dir.exists():
            raise ValueError(f"Skill directory not found: {skill_dir}")
        output = output_path or str(self.skills_dir / f"{name}.zip")
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(skill_dir):
                for file in files:
                    file_path = os.path.join(root, file)
                    arc_name = os.path.relpath(file_path, skill_dir)
                    zf.write(file_path, arc_name)
        return output


# Global
skill_manager = SkillManager()
