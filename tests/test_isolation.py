"""Per-user isolation: one user can never read, list or delete another user's sessions."""
import json
import time
import uuid

from fastapi.testclient import TestClient

from app import db
from app.main import app


def _user(client, name):
    r = client.post("/api/auth/register", json={"username": name, "passcode": "pass1234", "display_name": name})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    uid = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()["user_id"]
    return {"Authorization": f"Bearer {tok}"}, uid


def _session(uid):
    sid = uuid.uuid4().hex[:12]
    db.create_session({"session_id": sid, "user_id": uid, "role": "Data Scientist", "level": "medium", "quick": 1,
                       "mode": "text", "started_at": time.time(), "status": "completed", "resume_filename": "r.pdf",
                       "resume_version": "v1", "resume_json": "{}", "jd_filename": "jd.pdf", "jd_title": "DS",
                       "jd_json": "{}", "plan_json": "{}", "targeted": 0, "is_demo": 0})
    db.update_session(sid, overall_score=70, report_json=json.dumps({"overall_100": 70, "summary": {}}))
    return sid


def test_users_cannot_see_each_other():
    with TestClient(app) as client:
        h_a, uid_a = _user(client, f"alice{uuid.uuid4().hex[:6]}")
        h_b, uid_b = _user(client, f"bob{uuid.uuid4().hex[:6]}")
        sid_b = _session(uid_b)

        assert client.get(f"/api/sessions/{sid_b}/report", headers=h_b).status_code == 200
        assert client.get(f"/api/sessions/{sid_b}/report", headers=h_a).status_code == 404
        assert client.get(f"/api/interview/{sid_b}/state", headers=h_a).status_code == 404
        assert all(s["session_id"] != sid_b for s in client.get("/api/dashboard/history", headers=h_a).json())
        assert client.get("/api/dashboard/history").status_code == 401          # no token, no data

        client.delete("/api/me/data", headers=h_a)                               # A wipes A's data only
        assert client.get(f"/api/sessions/{sid_b}/report", headers=h_b).status_code == 200
