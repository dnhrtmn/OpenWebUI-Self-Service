"""Anträge: Liste, Detail, Vorabprüfung von Tools und Skills, Anlegen, Freigeben, Ablehnen,
Zurückziehen."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy import or_

from ..core import ADMIN_KINDS, LIMIT_STATES, OPEN_STATES, TARGET_LABEL, _now
from ..db import T, _count, _get, _list_light, _transition
from ..settings import _kind_enabled, _settings
from ..access import (
    _audience_names, _can_decide, _can_decide_ctx, _decide_ctx, _grant_tuples, _share_types, _user_audiences,
)
from ..security import _audit, _rate_limit, _require_bearer
from ..items import _get_item
from ..connectors import _catalog
from ..analysis.tool import _analyze_tool
from ..analysis.skill import _analyze_skill
from ..analysis.run import _run_analysis
from ..submit import _create_request
from ..kinds.share import _changes, _release_id, _release_meta, _release_of, _snapshot, _snapshot_sha
from ..approval import _approve, _reject
from .schemas import AnalyzeBody, DecisionBody, RequestBody, SkillAnalyzeBody
from .common import _active_user, _check_skill_id, _check_tool_id, _public, _skill_files_for, _users_map


def _routes_requests(router, prefix: str) -> None:
    """Anträge: Liste, Detail, Vorabprüfung, Anlegen, Freigeben, Ablehnen, Zurückziehen."""
    @router.get(f"{prefix}/api/requests", include_in_schema=False)
    async def list_requests(scope: str = "mine", page: int = 1, per_page: int = 20, user=Depends(_active_user)):
        # Listen ohne Code und Dateien, seitenweise und in SQL gefiltert (S05). Inhalt: Detail-Endpunkt.
        v, _ = await _settings()
        page, per_page = max(1, page), min(max(1, per_page), 100)
        if scope == "pending":
            # Erst die Rolle, dann die Datenbank (S34): Wer nichts entscheidet, löst keine Abfrage aus.
            ctx = await _decide_ctx(user, v)
            if not (ctx["central"] or ctx["admin"] or any(gid in ctx["member"] for gid in ctx["resp"].values())):
                raise HTTPException(status_code=403)
            # Zuständigkeit je Antrag (zentral, Fachbereich, Datenverantwortliche) in Python; offene Anträge
            # sind wenige Hundert und werden ohne Code, Dateien und Snapshots geladen.
            where = [T.c.status.in_(OPEN_STATES)]
            if not ctx["admin"]:
                where.append(or_(T.c.kind.is_(None), T.c.kind.notin_(ADMIN_KINDS)))
            mine_ok = [r for r in await _list_light(*where, limit=2000) if _can_decide_ctx(ctx, r, v)]
            total = len(mine_ok)
            rows = mine_ok[(page - 1) * per_page: page * per_page]
        else:
            where = (T.c.user_id == user.id,)
            total = await _count(*where)
            rows = await _list_light(*where, limit=per_page, offset=(page - 1) * per_page)
        names = await _audience_names()
        users = await _users_map({r["user_id"] for r in rows} | {r["decided_by"] for r in rows if r["decided_by"]})
        return {"items": [_public(r, names, users, with_content=False) for r in rows],
                "total": total, "page": page, "per_page": per_page}

    @router.get(f"{prefix}/api/requests/{{req_id}}", include_in_schema=False)
    async def request_detail(req_id: str, user=Depends(_active_user)):
        v, _ = await _settings()
        rec = await _get(req_id)
        if rec is None or (rec["user_id"] != user.id and not await _can_decide(user, rec, v)):
            raise HTTPException(status_code=404, detail="Antrag nicht gefunden.")
        names = await _audience_names()
        users = await _users_map({rec["user_id"], rec.get("decided_by")})
        out = _public(rec, names, users, with_content=True)
        p = rec.get("payload") or {}
        if rec["kind"] == "share" and p.get("mode") == "copy" and p.get("snapshot"):
            try:
                pub = await _release_of(rec["target_id"])
            except LookupError as e:
                pub, out["release_error"] = None, str(e)
            out["release"] = {
                "published_id": p.get("published_id"),
                "exists": pub is not None,
                "version": _release_meta(pub).get("version") if pub else None,
                "audience_now": [{"type": t, "id": i, "name": names.get((t, i), i)}
                                 for t, i, _ in _grant_tuples(pub.access_grants)] if pub else [],
                "changes": _changes(_snapshot(pub) if pub else None, p["snapshot"]),
            }
        return out

    @router.post(f"{prefix}/api/tools/analyze", include_in_schema=False)
    async def analyze(request: Request, body: AnalyzeBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        await _rate_limit(request, user, "analyze", v)
        if len(body.content.encode()) > int(v["tool_max_kb"]) * 1024:
            raise HTTPException(status_code=413, detail=f"Code größer als {v['tool_max_kb']} KB.")
        return await _run_analysis(_analyze_tool, body.content)

    @router.post(f"{prefix}/api/skills/analyze", include_in_schema=False)
    async def analyze_skill(request: Request, body: SkillAnalyzeBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        await _rate_limit(request, user, "analyze", v)
        files, _meta = await _skill_files_for(user, body.source_skill_id, body.content, v)
        return await _run_analysis(_analyze_skill, files, v)

    @router.post(f"{prefix}/api/requests", include_in_schema=False)
    async def create(request: Request, body: RequestBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        await _rate_limit(request, user, "write", v)
        if not _kind_enabled(body.kind, v):
            raise HTTPException(status_code=403, detail="Diese Antragsart ist deaktiviert.")
        if not body.justification.strip():
            raise HTTPException(status_code=400, detail="Begründung fehlt.")
        common = dict(description=body.description, justification=body.justification,
                      audience=body.audience, source="portal", v=v)

        if body.kind == "knowledge":
            rec = await _create_request(user, kind="knowledge", name=body.name, **common)

        elif body.kind == "share":
            if not body.target_type or not body.target_id:
                raise HTTPException(status_code=400, detail="Modell oder Skill fehlt.")
            if body.target_type not in _share_types(v):
                raise HTTPException(status_code=403, detail=f"{TARGET_LABEL[body.target_type]}s werden nicht per Freigabe-Antrag geteilt."
                                    + (" Bitte „Skill einreichen“ nutzen." if body.target_type == "skill" else ""))
            item = await _get_item(body.target_type, body.target_id)
            if item is None or item.user_id != user.id:
                raise HTTPException(status_code=404, detail="Nur eigene Modelle und Skills können freigegeben werden.")
            if not body.audience:
                raise HTTPException(status_code=400, detail="Bitte mindestens eine Gruppe oder ein Team wählen.")
            share_payload = None
            if body.target_type == "model" and v.get("share_mode", "copy") == "copy":
                try:  # ID der Kopie darf nicht fremd belegt sein
                    await _release_of(item.id)
                except LookupError as e:
                    raise HTTPException(status_code=409, detail=str(e))
                snap = _snapshot(item)
                share_payload = {"mode": "copy", "published_id": _release_id(item.id), "snapshot": snap,
                                 "snapshot_sha256": _snapshot_sha(snap)}
            rec = await _create_request(
                user, kind="share", name=item.name, target_type=body.target_type, target_id=item.id,
                payload=share_payload,
                conflicts=[((T.c.kind == "share", T.c.target_type == body.target_type, T.c.target_id == item.id,
                             T.c.status.in_(LIMIT_STATES)), "Für dieses Objekt läuft bereits ein Freigabe-Antrag.")],
                **common)

        elif body.kind == "connector":
            entry = next((c for c in await _catalog(user, v) if c["key"] == body.connector_key), None)
            if entry is None:
                raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
            if entry["my_access"] and not body.audience:
                raise HTTPException(status_code=409, detail="Sie haben bereits Zugriff auf diesen Konnektor.")
            if not entry["requestable"]:
                raise HTTPException(status_code=403, detail=entry.get("not_requestable_reason") or "Für diesen Konnektor sind keine Anträge möglich.")
            if any(a.type != "group" for a in body.audience):
                raise HTTPException(status_code=400, detail="Konnektoren lassen sich nur für Personen und Gruppen freigeben, nicht für Teams.")
            personal = not body.audience
            if not personal:  # vor dem Anlegen prüfen: nur eigene Gruppen
                own = {a["id"] for a in await _user_audiences(user) if a["type"] == "group"}
                if not any(a.id in own for a in body.audience):
                    raise HTTPException(status_code=400, detail="Nur eigene Gruppen können gewählt werden.")
            rec = await _create_request(
                user, kind="connector", name=entry["name"], target_type="connector", target_id=entry["key"],
                payload={"personal": personal, "type": entry["type"]},
                conflicts=[((T.c.kind == "connector", T.c.target_id == entry["key"], T.c.user_id == user.id,
                             T.c.status.in_(LIMIT_STATES)), "Für diesen Konnektor läuft bereits ein Antrag von Ihnen.")],
                **common)

        elif body.kind == "skill":
            from open_webui.models.skills import Skills

            skill_id = _check_skill_id(body.skill_id)
            files, meta = await _skill_files_for(user, body.source_skill_id, body.content, v)
            analysis = await _run_analysis(_analyze_skill, files, v)
            if not analysis["ok"]:
                raise HTTPException(status_code=400, detail=f"Skill nicht einreichbar: {analysis['error']}")
            fm = analysis["frontmatter"]
            name = (body.name or fm.get("name") or skill_id).strip()
            if await Skills.get_skill_by_id(skill_id) is not None:
                raise HTTPException(status_code=409, detail="Diese Skill-ID ist bereits vergeben.")
            if await Skills.get_skill_by_name(name) is not None:
                raise HTTPException(status_code=409, detail="Ein Skill mit diesem Namen existiert bereits.")
            common["description"] = body.description or fm.get("description", "")
            rec = await _create_request(
                user, kind="skill", name=name, target_type="skill", target_id=skill_id,
                payload={"files": files, "analysis": analysis, **(meta or {})},
                conflicts=[((T.c.kind == "skill", T.c.target_id == skill_id, T.c.status.in_(LIMIT_STATES)),
                            "Für diese Skill-ID läuft bereits eine Einreichung.")],
                **common)

        else:  # tool: nur Einreichung, die ID ist ein Vorschlag (auch für ein vorhandenes Tool)
            tool_id = _check_tool_id(body.tool_id)
            content = body.content or ""
            if len(content.encode()) > int(v["tool_max_kb"]) * 1024:
                raise HTTPException(status_code=413, detail=f"Code größer als {v['tool_max_kb']} KB.")
            analysis = await _run_analysis(_analyze_tool, content)
            if not analysis["ok"]:
                raise HTTPException(status_code=400, detail=f"Code nicht einreichbar: {analysis['error']}")
            rec = await _create_request(
                user, kind="tool", name=body.name or tool_id, target_type="tool", target_id=tool_id,
                payload={"content": content, "analysis": analysis},
                conflicts=[((T.c.kind == "tool", T.c.target_id == tool_id, T.c.status.in_(LIMIT_STATES)),
                            "Für diese Tool-ID läuft bereits eine Einreichung.")],
                **common)
        return {"ok": True, "id": rec["id"]}

    async def _load_for_decision(req_id: str, user, v: dict) -> dict:
        rec = await _get(req_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Antrag nicht gefunden.")
        if not await _can_decide(user, rec, v):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für diese Antragsart.")
        return rec

    @router.post(f"{prefix}/api/requests/{{req_id}}/approve", include_in_schema=False)
    async def approve(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        rec = await _load_for_decision(req_id, user, v)
        done = await _approve(request, user, rec, body.comment, body.audience, v, confirm=body.confirm)
        return {"ok": True, "knowledge_id": done.get("knowledge_id"), "target_id": done.get("target_id")}

    @router.post(f"{prefix}/api/requests/{{req_id}}/reject", include_in_schema=False)
    async def reject(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        rec = await _load_for_decision(req_id, user, v)
        await _reject(user, rec, body.comment, v)
        return {"ok": True}

    @router.post(f"{prefix}/api/requests/{{req_id}}/withdraw", include_in_schema=False)
    async def withdraw(request: Request, req_id: str, user=Depends(_active_user)):
        _require_bearer(request)
        rec = await _get(req_id)
        if rec is None or rec["user_id"] != user.id:
            raise HTTPException(status_code=404)
        done = await _transition(req_id, OPEN_STATES, {"status": "withdrawn", "decided_at": _now()})
        if done is None:
            raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
        _audit("withdrawn", done, user)
        return {"ok": True}
