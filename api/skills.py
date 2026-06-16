"""
Skills API - Skill management endpoints.
"""
import os
from flask import Blueprint, request, jsonify

from skills.manager import skill_manager

skills_bp = Blueprint("skills", __name__)


@skills_bp.route("/api/skills/list", methods=["GET"])
def list_skills():
    """List all installed skills."""
    category = request.args.get("category")
    skills = skill_manager.list_skills(category=category)
    return jsonify({"skills": skills, "total": len(skills)})


@skills_bp.route("/api/skills/install", methods=["POST"])
def install_skill():
    """Install a skill from a zip file upload or directory path."""
    # Check for file upload
    if "file" in request.files:
        file = request.files["file"]
        if not file.filename.endswith(".zip"):
            return jsonify({"error": "Only .zip files are supported"}), 400

        # Save uploaded file temporarily
        temp_path = os.path.join("data", "temp_skill.zip")
        os.makedirs(os.path.dirname(temp_path), exist_ok=True)
        file.save(temp_path)

        try:
            name = request.form.get("name")
            skill = skill_manager.install_skill(temp_path, name=name)
            return jsonify({"success": True, "skill": skill.to_dict()})
        except Exception as e:
            return jsonify({"error": str(e)}), 400
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    # Check for directory path
    data = request.get_json()
    if data and data.get("path"):
        try:
            skill = skill_manager.install_skill(data["path"], name=data.get("name"))
            return jsonify({"success": True, "skill": skill.to_dict()})
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    return jsonify({"error": "No file or path provided"}), 400


@skills_bp.route("/api/skills/<name>", methods=["GET"])
def get_skill(name):
    """Get skill details."""
    skill = skill_manager.get_skill(name)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    return jsonify({"skill": skill.to_dict()})


@skills_bp.route("/api/skills/<name>", methods=["DELETE"])
def uninstall_skill(name):
    """Uninstall a skill."""
    if skill_manager.uninstall_skill(name):
        return jsonify({"success": True})
    return jsonify({"error": "Skill not found"}), 404


@skills_bp.route("/api/skills/<name>/toggle", methods=["POST"])
def toggle_skill(name):
    """Enable or disable a skill."""
    skill = skill_manager.get_skill(name)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404

    if skill.enabled:
        skill_manager.disable_skill(name)
    else:
        skill_manager.enable_skill(name)

    return jsonify({"name": name, "enabled": not skill.enabled})


@skills_bp.route("/api/skills/<name>/export", methods=["GET"])
def export_skill(name):
    """Export a skill as a zip file."""
    try:
        output_path = skill_manager.export_skill(name)
        from flask import send_file
        return send_file(output_path, as_attachment=True, download_name=f"{name}.zip")
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@skills_bp.route("/api/skills/<name>/prompt", methods=["GET"])
def get_skill_prompt(name):
    """Read a skill's prompt.md content."""
    skill = skill_manager.get_skill(name)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    prompt_path = skill_manager.skills_dir / name / "prompt.md"
    if not prompt_path.exists():
        return jsonify({"content": "", "exists": False})
    try:
        content = prompt_path.read_text(encoding="utf-8")
        return jsonify({"content": content, "exists": True, "lines": content.count("\n") + 1, "size": len(content.encode("utf-8"))})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@skills_bp.route("/api/skills/<name>/prompt", methods=["POST"])
def save_skill_prompt(name):
    """Save a skill's prompt.md content."""
    skill = skill_manager.get_skill(name)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    data = request.get_json()
    if not data or "content" not in data:
        return jsonify({"error": "No content provided"}), 400
    prompt_path = skill_manager.skills_dir / name / "prompt.md"
    try:
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text(data["content"], encoding="utf-8")
        # Also update system_prompt in memory
        skill.system_prompt = data["content"]
        return jsonify({"success": True, "lines": data["content"].count("\n") + 1})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@skills_bp.route("/api/skills/<name>/update", methods=["POST"])
def update_skill(name):
    """Update skill metadata."""
    skill = skill_manager.get_skill(name)
    if not skill:
        return jsonify({"error": "Skill not found"}), 404
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data"}), 400
    if "description" in data:
        skill.description = data["description"]
    if "category" in data:
        skill.category = data["category"]
    if "tags" in data:
        skill.tags = data["tags"] if isinstance(data["tags"], list) else [t.strip() for t in data["tags"].split(",") if t.strip()]
    if "when_to_use" in data:
        skill.when_to_use = data["when_to_use"]
    if "allowed_tools" in data:
        val = data["allowed_tools"]
        if isinstance(val, str):
            skill.allowed_tools = [t.strip() for t in val.split(",") if t.strip()]
        elif isinstance(val, list):
            skill.allowed_tools = val
    if "model" in data:
        skill.model = data["model"]
    if "effort" in data:
        skill.effort = data["effort"]
    skill_manager._save_manifest(skill)
    return jsonify({"success": True})


@skills_bp.route("/api/skills/create", methods=["POST"])
def create_skill():
    """Create a new skill."""
    data = request.get_json()
    if not data or not data.get("name"):
        return jsonify({"error": "Skill name required"}), 400

    try:
        skill = skill_manager.create_skill(
            name=data["name"],
            description=data.get("description", ""),
            category=data.get("category", "general"),
            tags=data.get("tags", []),
            system_prompt=data.get("system_prompt", ""),
        )
        return jsonify({"success": True, "skill": skill.to_dict()})
    except Exception as e:
        return jsonify({"error": str(e)}), 400
