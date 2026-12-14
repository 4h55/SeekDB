"""认证与权限：会话 + 角色装饰器。"""
from __future__ import annotations

from functools import wraps

from flask import flash, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import db


class BusinessError(Exception):
    """业务异常：可预期的错误，带用户可读提示。"""

    def __init__(self, message: str, code: str = "BIZ_ERROR", http_status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status


def hash_password(raw: str) -> str:
    return generate_password_hash(raw)


def authenticate(card_no: str, password: str):
    row = db.query_one(
        "SELECT id, card_no, name, role, password_hash, status, max_borrow "
        "FROM reader WHERE card_no = %s",
        (card_no,),
    )
    if row is None or not check_password_hash(row["password_hash"], password):
        raise BusinessError("卡号或密码错误", "AUTH_FAILED", 401)
    if row["status"] != "active":
        raise BusinessError("该账号已被冻结，请联系管理员", "ACCOUNT_FROZEN", 403)
    return row


def load_current_user():
    uid = session.get("uid")
    if not uid:
        g.user = None
        return
    g.user = db.query_one(
        "SELECT id, card_no, name, role, status, max_borrow FROM reader WHERE id = %s",
        (uid,),
    )
    if g.user is None or g.user["status"] != "active":
        session.clear()
        g.user = None


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.get("user") is None:
            flash("请先登录", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.get("user") is None:
            flash("请先登录", "error")
            return redirect(url_for("login", next=request.path))
        if g.user["role"] != "admin":
            raise BusinessError("无权限执行该操作（需要管理员）", "FORBIDDEN", 403)
        return view(*args, **kwargs)

    return wrapper
