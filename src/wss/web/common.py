"""Gemeinsame Hilfen der Routen: aktive Person, Ausgabe von Anträgen, ID-Prüfung, Skill-Dateien."""

import re
from typing import Optional

from fastapi import Depends, HTTPException

from open_webui.models.users import Users
from open_webui.utils.auth import get_verified_user

from ..core import ADMIN_KINDS, ITEM_LABEL
from ..settings import _settings
from ..items import _get_item
from ..analysis.skill import _file_size


async def _active_user(user=Depends(get_verified_user)):
    # Routen überleben Deaktivieren/Löschen bis zum Neustart -> bei jedem Aufruf prüfen.
    v, active = await _settings()
    if not active or not v.get("portal_enabled", True):
        raise HTTPException(status_code=404)
    return user


def _public(rec: dict, names: dict[tuple, str], users: dict[str, dict], with_content: bool) -> dict:
    out = {k: rec.get(k) for k in ("id", "kind", "name", "description", "justification", "status", "source",
                                    "decision_comment", "knowledge_id", "target_type", "target_id",
                                    "created_at", "decided_at")}
    out["audience"] = [{**a, "name": names.get((a["type"], a["id"]), a["id"])} for a in rec.get("audience") or []]
    out["requester"] = users.get(rec["user_id"])
    out["decided_by"] = users.get(rec.get("decided_by")) if rec.get("decided_by") else None
    payload = rec.get("payload") or {}
    if rec["kind"] in ADMIN_KINDS:
        out["analysis"] = payload.get("analysis")
        out["sha256"] = payload.get("sha256")
    if rec["kind"] == "share":
        out["drift"] = payload.get("drift")
        out["mode"] = payload.get("mode") or "grant"
        out["published_id"] = payload.get("published_id")
        out["version"] = payload.get("version")
    if payload.get("purged_at"):
        out["purged_at"] = payload["purged_at"]
    if rec.get("status") == "failed" and payload.get("interrupted"):
        out["interrupted"] = payload["interrupted"]
    if rec["kind"] == "connector" and payload.get("recert"):
        out["recert"] = payload["recert"]
    if rec["kind"] == "connector" and payload.get("missing"):
        out["missing"] = payload.get("missing")
    if rec["kind"] == "tool" and with_content:
        out["content"] = payload.get("content")
    if rec["kind"] == "skill":
        out["source_skill_id"] = payload.get("source_skill_id")
        if with_content:
            out["files"] = payload.get("files")
    if rec["kind"] == "connector":
        out["personal"] = bool(payload.get("personal"))
        out["connector_type"] = payload.get("type")
    if rec["kind"] == "access":
        out["personal"] = bool(payload.get("personal"))
        out["catalog_id"] = payload.get("catalog_id")
        out["object_id"] = payload.get("object_id")
        out["item_label"] = ITEM_LABEL.get(rec.get("target_type"), rec.get("target_type"))
        out["version"] = payload.get("version")
    return out


async def _users_map(ids: set[str]) -> dict[str, dict]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    try:  # eine Abfrage statt einer je Person (S05)
        users = await Users.get_users_by_user_ids(list(ids))
    except Exception:
        users = [u for u in [await Users.get_user_by_id(uid) for uid in ids] if u]
    return {u.id: {"id": u.id, "name": u.name, "email": u.email} for u in users}


def _check_tool_id(tool_id: str) -> str:
    tool_id = (tool_id or "").strip()
    if not tool_id or not tool_id.isidentifier():
        raise HTTPException(status_code=400, detail="Tool-ID: nur Buchstaben, Ziffern und Unterstrich, nicht mit Ziffer beginnen.")
    return tool_id.lower()


def _check_skill_id(skill_id: str) -> str:
    # Gleiche Regel wie create_new_skill: klein, Leerzeichen -> '-', nur [a-z0-9_-].
    skill_id = (skill_id or "").strip().lower().replace(" ", "-")
    if not re.fullmatch(r"[a-z0-9_-]+", skill_id):
        raise HTTPException(status_code=400, detail="Skill-ID: nur Kleinbuchstaben, Ziffern, '-' und '_'.")
    return skill_id


async def _skill_files_for(user, source_skill_id: Optional[str], content: Optional[str], v: dict) -> tuple[list, Optional[dict]]:
    """Dateien aus eigenem Skill (Snapshot) oder aus eingefügter SKILL.md."""
    source = None
    if source_skill_id:
        source = await _get_item("skill", source_skill_id)
        if source is None or source.user_id != user.id:
            raise HTTPException(status_code=404, detail="Nur eigene Skills können als Quelle dienen.")
        files = list((source.data or {}).get("files") or []) or [{"path": "SKILL.md", "content": source.content}]
    else:
        if not (content or "").strip():
            raise HTTPException(status_code=400, detail="SKILL.md fehlt.")
        files = [{"path": "SKILL.md", "content": content}]
    files = [{k: f.get(k) for k in ("path", "content", "encoding") if f.get(k) is not None} for f in files]
    if len(files) > int(v.get("skill_max_files") or 50):
        raise HTTPException(status_code=413, detail=f"Mehr als {v.get('skill_max_files')} Dateien.")
    if sum(_file_size(f) for f in files) > int(v["skill_max_kb"]) * 1024:
        raise HTTPException(status_code=413, detail=f"Skill größer als {v['skill_max_kb']} KB.")
    meta = {"source_skill_id": source.id, "source_version_id": getattr(source, "version_id", None)} if source else None
    return files, meta
