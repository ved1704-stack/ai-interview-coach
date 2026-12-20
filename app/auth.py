"""Minimal identity so history stays personal: username + passcode (bcrypt-hashed, never stored in plain text),
or guest mode (data is wiped on sign-out)."""
import re
import secrets
import uuid
from typing import Optional

import bcrypt
from fastapi import Header, HTTPException

from app import db


def _hash(passcode: str) -> str:
    return bcrypt.hashpw(passcode.encode(), bcrypt.gensalt()).decode()


def register(username: str, passcode: str, display_name: str = "") -> str:
    username = (username or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.\-]{3,32}", username):
        raise HTTPException(400, detail={"message": "Username: 3-32 letters, numbers, dot, dash or underscore."})
    if len(passcode or "") < 4:
        raise HTTPException(400, detail={"message": "Passcode must be at least 4 characters."})
    if db.get_user_by_username(username):
        raise HTTPException(409, detail={"message": "That username is taken. Sign in instead?"})
    uid = uuid.uuid4().hex[:16]
    db.create_user(uid, username, display_name.strip() or username, _hash(passcode), False)
    return _issue(uid)


def login(username: str, passcode: str) -> str:
    u = db.get_user_by_username((username or "").strip().lower())
    if not u or not u["pass_hash"] or not bcrypt.checkpw((passcode or "").encode(), u["pass_hash"].encode()):
        raise HTTPException(401, detail={"message": "Wrong username or passcode."})
    return _issue(u["user_id"])


def guest() -> str:
    uid = "g_" + uuid.uuid4().hex[:14]
    db.create_user(uid, uid, "Guest", "", True)
    return _issue(uid)


def _issue(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    db.save_token(token, user_id)
    return token


def current_user(authorization: Optional[str] = Header(default=None)) -> str:
    """FastAPI dependency: every data endpoint resolves the user from the token and filters by user_id."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    uid = db.user_for_token(token) if token else None
    if not uid:
        raise HTTPException(401, detail={"message": "Please sign in."})
    return uid
