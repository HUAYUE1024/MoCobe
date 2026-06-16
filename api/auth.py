"""
Auth API - User registration, login, logout, profile management.
"""
import logging
from functools import wraps
from flask import Blueprint, request, jsonify, make_response

from models.user import user_manager

logger = logging.getLogger(__name__)
auth_bp = Blueprint("auth", __name__)


def get_current_user():
    """Get current user from cookie token."""
    token = request.cookies.get("mc_token", "")
    if not token:
        token = request.headers.get("X-Auth-Token", "")
    return user_manager.get_user_by_token(token)


def login_required(f):
    """Decorator: require authenticated user."""
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "Login required"}), 401
        request.current_user = user
        return f(*args, **kwargs)
    return decorated


@auth_bp.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data"}), 400
    username = data.get("username", "").strip()
    password = data.get("password", "")
    email = data.get("email", "").strip() or None
    display_name = data.get("display_name", "").strip() or None

    user, err = user_manager.register(username, password, email, display_name)
    if err:
        return jsonify({"error": err}), 400

    # Auto-login after register
    user, token, _ = user_manager.login(username, password)
    resp = make_response(jsonify({"success": True, "user": user.to_dict()}))
    resp.set_cookie("mc_token", token, max_age=86400*30, httponly=True, samesite="Lax", path="/")
    return resp


@auth_bp.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data"}), 400
    username = data.get("username", "").strip()
    password = data.get("password", "")

    user, token, err = user_manager.login(username, password)
    if err:
        return jsonify({"error": err}), 400

    resp = make_response(jsonify({"success": True, "user": user.to_dict()}))
    resp.set_cookie("mc_token", token, max_age=86400*30, httponly=True, samesite="Lax", path="/")
    return resp


@auth_bp.route("/api/auth/logout", methods=["POST"])
def logout():
    token = request.cookies.get("mc_token", "")
    if token:
        user_manager.logout(token)
    resp = make_response(jsonify({"success": True}))
    resp.delete_cookie("mc_token", path="/")
    return resp


@auth_bp.route("/api/auth/me", methods=["GET"])
def me():
    user = get_current_user()
    if not user:
        return jsonify({"authenticated": False}), 200
    return jsonify({"authenticated": True, "user": user.to_dict()})


@auth_bp.route("/api/auth/profile", methods=["POST"])
@login_required
def update_profile():
    data = request.get_json()
    user = request.current_user
    user_manager.update_profile(
        user.id,
        display_name=data.get("display_name"),
        email=data.get("email"),
    )
    updated = user_manager.get_user_by_id(user.id)
    return jsonify({"success": True, "user": updated.to_dict()})


@auth_bp.route("/api/auth/password", methods=["POST"])
@login_required
def change_password():
    data = request.get_json()
    user = request.current_user
    ok, err = user_manager.change_password(
        user.id,
        old_password=data.get("old_password", ""),
        new_password=data.get("new_password", ""),
    )
    if not ok:
        return jsonify({"error": err}), 400
    return jsonify({"success": True})


@auth_bp.route("/api/auth/users", methods=["GET"])
def list_users():
    users = user_manager.list_users()
    return jsonify({"users": users, "total": len(users)})
