"""Katalog des Marktplatzes (ab 2.0): Einträge, Sichtbarkeit, Pflegerechte und die Objekte dahinter.

Ein Eintrag verweist auf ein geprüftes Objekt, das es in Open WebUI schon gibt (item_type,
object_id). Hinzufügen vergibt Lesezugriff über einen Antrag der Art access, bei Konnektoren der
Art connector. Kopiert oder installiert wird nichts."""

import hashlib
import json
import uuid
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from open_webui.internal.db import get_async_db_context

from .core import ITEM_LABEL, LIMIT_STATES, _STATE, _csv, log, _now
from .db import T, T_CAT, _list, _list_light
from .access import _admin_user_ids, _approver_user_ids, _group_member_ids, _member_ids, _responsibilities
from .connectors import _catalog, _conn_access, _conn_config, _conn_key, _conn_metas, _conn_name, _connections, _model_tool_ids
from .notify import _inbox
from .fingerprint import _dump, _item_hash

# ---- Rechte ----

async def _provider_ctx(user, v: dict) -> dict:
    """Wer im Katalog pflegt: Admins alles, Mitglieder der Anbietergruppen die Einträge ihrer Gruppe."""
    member = await _member_ids(user)
    providers = set(_csv(v.get("catalog_provider_group_ids", "")))
    return {"admin": user.role == "admin", "member": member, "groups": providers & member, "providers": providers}


def _is_provider(pctx: dict) -> bool:
    return pctx["admin"] or bool(pctx["groups"])


def _can_maintain(pctx: dict, entry: dict) -> bool:
    return pctx["admin"] or (entry.get("provider_group_id") or None) in pctx["groups"]


def _provider_of(entry: Optional[dict], v: dict) -> Optional[str]:
    """Zuständige Anbietergruppe: die aktuelle des Eintrags, und nur, solange sie in
    catalog_provider_group_ids steht (S02, S05). Sonst None = zentrale Freigabe."""
    pg = (entry or {}).get("provider_group_id")
    return pg if pg and pg in set(_csv(v.get("catalog_provider_group_ids", ""))) else None


def _visible(entry: dict, member: set) -> bool:
    """Für Nutzer:innen sichtbar: veröffentlicht, nicht zur erneuten Prüfung markiert und für alle
    oder eine eigene Gruppe freigegeben."""
    if entry["status"] != "published" or entry.get("review_reason"):
        return False
    vis = entry.get("visibility") or []
    return "*" in vis or bool(member & set(vis))


def _outside_visibility(entry: dict, audience) -> list[dict]:
    """Zielgruppen, die den Eintrag nicht sehen dürfen (S01). Die Sichtbarkeit ist eine Grenze:
    bei „alle“ jede Gruppe und jedes Team, sonst nur Gruppen aus der Sichtbarkeit, keine Teams."""
    vis = entry.get("visibility") or []
    aud = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in audience or []]
    if "*" in vis:
        return []
    return [a for a in aud if a.get("type") != "group" or a.get("id") not in vis]


# ---- Einträge ----

def _entry(r) -> dict:
    d = dict(r._mapping)
    for k in ("tags", "visibility", "open_for"):
        d[k] = list(d.get(k) or [])
    return d


async def _cat_list() -> list[dict]:
    """Alle Einträge ohne Beschreibung (Last), nach Titel sortiert."""
    cols = [col for col in T_CAT.c if col.name != "description"]
    async with get_async_db_context() as db:
        rows = (await db.execute(select(*cols).order_by(T_CAT.c.title))).all()
    return [_entry(r) for r in rows]


async def _cat_get(entry_id: Optional[str]) -> Optional[dict]:
    if not entry_id:
        return None
    async with get_async_db_context() as db:
        r = (await db.execute(select(T_CAT).where(T_CAT.c.id == entry_id))).first()
    return _entry(r) if r is not None else None


async def _cat_insert(values: dict, user_id: str) -> dict:
    now = _now()
    rec = {**values, "id": str(uuid.uuid4()), "created_by": user_id, "updated_by": user_id, "created_at": now,
           "updated_at": now}
    async with get_async_db_context() as db:
        try:
            await db.execute(insert(T_CAT).values(**rec))
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(status_code=409, detail="Dieses Objekt steht schon im Katalog.")
    return rec


async def _cat_update(entry_id: str, values: dict, user_id: str) -> Optional[dict]:
    async with get_async_db_context() as db:
        await db.execute(update(T_CAT).where(T_CAT.c.id == entry_id)
                         .values(**values, updated_by=user_id, updated_at=_now()))
        await db.commit()
    return await _cat_get(entry_id)


async def _cat_delete(entry_id: str) -> bool:
    async with get_async_db_context() as db:
        res = await db.execute(delete(T_CAT).where(T_CAT.c.id == entry_id))
        await db.commit()
        return bool(res.rowcount)


def _matches(e: dict, q: str, item_type: str, category: str) -> bool:
    if item_type and e["item_type"] != item_type:
        return False
    if category and e["category"] != category:
        return False
    if q:
        hay = " ".join([e["title"], e["summary"], e["category"], " ".join(e["tags"]), ITEM_LABEL.get(e["item_type"], "")])
        return all(w in hay.lower() for w in q.lower().split())
    return True


# ---- Objekte in Open WebUI ----

async def _object(item_type: str, object_id: Optional[str]):
    """Objekt zum Eintrag, None wenn es nicht (mehr) existiert. Konnektoren: die Verbindung als dict."""
    if not object_id:
        return None
    try:
        if item_type == "model":
            from open_webui.models.models import Models

            return await Models.get_model_by_id(object_id)
        if item_type == "skill":
            from open_webui.models.skills import Skills

            return await Skills.get_skill_by_id(object_id)
        if item_type == "prompt":
            from open_webui.models.prompts import Prompts

            return await Prompts.get_prompt_by_id(object_id)
        if item_type == "knowledge":
            from open_webui.models.knowledge import Knowledges

            return await Knowledges.get_knowledge_by_id(object_id)
        if item_type == "tool":
            from open_webui.models.tools import Tools

            return await Tools.get_tool_by_id(object_id)
        if item_type == "connector":
            for idx, conn in enumerate(await _connections()):
                if _conn_key(conn, idx)[0] == object_id:
                    return {**conn, "_idx": idx}
    except Exception as e:
        log.warning("self-service: Objekt %s/%s nicht lesbar: %s", item_type, object_id, e)
    return None


def _object_name(item_type: str, obj) -> str:
    if item_type == "connector":
        return _conn_name(obj, obj.get("_idx", 0))
    return getattr(obj, "name", None) or getattr(obj, "command", None) or getattr(obj, "id", "")


async def _objects_of(item_type: str) -> list[tuple]:
    """(ID, Name, Objekt) aller Objekte eines Typs. Einige Hundert je Typ, einmal je Pflegeaufruf."""
    try:
        if item_type == "model":
            from open_webui.models.models import Models

            objs = await Models.get_all_models()
        elif item_type == "skill":
            from open_webui.models.skills import Skills

            objs = await Skills.get_skills()
        elif item_type == "prompt":
            from open_webui.models.prompts import Prompts

            objs = await Prompts.get_prompts()
        elif item_type == "knowledge":
            from open_webui.models.knowledge import Knowledges

            objs = await Knowledges.get_knowledge_bases()
        elif item_type == "tool":
            from open_webui.models.tools import Tools

            objs = await Tools.get_tools(defer_content=True)
        else:
            return [(_conn_key(c, i)[0], _conn_name(c, i), {**c, "_idx": i}) for i, c in enumerate(await _connections())]
    except Exception as e:
        log.warning("self-service: %s nicht lesbar: %s", ITEM_LABEL.get(item_type, item_type), e)
        return []
    return [(o.id, _object_name(item_type, o), o) for o in objs]


async def _eligible(user, item_type: str, object_id: str, obj, v: dict, admins: set, metas: dict) -> Optional[str]:
    """Darf diese Person das Objekt aufnehmen? None = ja, sonst der Grund. In den Katalog kommen nur
    geprüfte Objekte: Modelle, Skills und Tools von Admins oder dem Veröffentlichungskonto (eigene
    Modelle und Skills laufen vorher durch Freigabe bzw. Einreichung), eigene Prompt-Vorlagen und
    Wissensdatenbanken, Konnektoren mit Katalogangaben."""
    if obj is None:
        return "Objekt existiert nicht."
    if item_type == "connector":
        if not _conn_config(obj).get("enable"):
            return "Konnektor ist deaktiviert."
        meta = metas.get(object_id, {})
        if meta.get("requestable") is False or meta.get("hidden"):
            return "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
        if user.role == "admin":
            return None
        owners = (await _responsibilities()).get(("connector", object_id))
        return None if owners and owners in await _member_ids(user) else "Konnektoren nehmen Admins oder die Datenverantwortlichen auf."
    owner = getattr(obj, "user_id", None)
    trusted = admins | ({v["publisher_user_id"]} if v.get("publisher_user_id") else set())
    if item_type in ("model", "skill", "tool"):
        if owner in trusted:
            return None
        return (f"Nur geprüfte {ITEM_LABEL[item_type]}e: im Besitz von Admins oder des Veröffentlichungskontos. "
                "Eigene Modelle zuerst über „Modell freigeben“, Skills über „Skill einreichen“.")
    if item_type == "prompt":
        return None if owner in trusted or owner == user.id else "Nur eigene Prompt-Vorlagen oder solche von Admins."
    if item_type == "knowledge":
        return None if user.role == "admin" or owner == user.id else "Wissensdatenbanken nehmen ihre Owner oder Admins auf."
    return "Unbekannter Inhaltstyp."


async def _candidates(user, item_type: str, v: dict) -> list[dict]:
    """Objekte, die diese Person aufnehmen darf und die noch nicht im Katalog stehen."""
    listed = {e["object_id"] for e in await _cat_list() if e["item_type"] == item_type}
    admins = await _admin_user_ids()
    metas = await _conn_metas() if item_type == "connector" else {}
    out = []
    for oid, name, obj in await _objects_of(item_type):
        if oid not in listed and await _eligible(user, item_type, oid, obj, v, admins, metas) is None:
            out.append({"id": oid, "name": name or oid})
    return sorted(out, key=lambda x: x["name"].lower())[:500]


# ---- Geprüfter Stand (S03) ----

def _fingerprint(item_type: str, obj) -> Optional[str]:
    """Fingerabdruck des geprüften Inhalts. Wissensdatenbanken (Dateien ändern sich gewollt) und
    Konnektoren (Prüfung über Katalogangaben) haben keinen."""
    if obj is None or item_type in ("knowledge", "connector"):
        return None
    if item_type in ("model", "skill"):
        return _item_hash(item_type, obj)
    data = {"content": getattr(obj, "content", None)}
    if item_type == "prompt":
        data["data"] = _dump(getattr(obj, "data", None))
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _baseline(item_type: str, obj, user_id: str) -> dict:
    return {"owner": getattr(obj, "user_id", None) if item_type != "connector" else None,
            "sha256": _fingerprint(item_type, obj), "at": _now(), "by": user_id}


async def _trust_issue(e: dict, obj, v: dict, admins: Optional[set] = None, metas: Optional[dict] = None) -> Optional[str]:
    """Ist das Objekt noch im geprüften Stand? None = ja, sonst der Grund. Gilt beim Veröffentlichen,
    Hinzufügen, Freigeben und stündlich in der Wartung."""
    item_type = e["item_type"]
    if obj is None:
        return "Das Objekt existiert nicht mehr."
    if item_type == "connector":
        if not _conn_config(obj).get("enable"):
            return "Der Konnektor ist deaktiviert."
        meta = (metas if metas is not None else await _conn_metas()).get(e["object_id"], {})
        if meta.get("requestable") is False or meta.get("hidden"):
            return "Für den Konnektor nimmt das Admin-Team keine Anträge mehr an."
        return None
    base = e.get("baseline") or {}
    owner = getattr(obj, "user_id", None)
    admins = admins if admins is not None else await _admin_user_ids()
    trusted = admins | ({v["publisher_user_id"]} if v.get("publisher_user_id") else set())
    if item_type in ("model", "skill", "tool") and owner not in trusted:
        return "Das Objekt gehört nicht mehr Admins oder dem Veröffentlichungskonto."
    if item_type in ("prompt", "knowledge") and base.get("owner") and owner != base["owner"] and owner not in trusted:
        return "Der Owner des Objekts hat gewechselt."
    if base.get("sha256") and _fingerprint(item_type, obj) != base["sha256"]:
        return "Das Objekt wurde seit der Prüfung geändert."
    return None


async def _flag_review(e: dict, reason: str, v: dict) -> bool:
    """Eintrag zur erneuten Prüfung markieren und ausblenden. Benachrichtigt genau einmal (CAS über
    review_reason IS NULL), auch wenn mehrere Replicas es gleichzeitig bemerken."""
    async with get_async_db_context() as db:
        res = await db.execute(update(T_CAT).where(T_CAT.c.id == e["id"], T_CAT.c.review_reason.is_(None))
                               .values(review_reason=reason[:300]))
        await db.commit()
    if not res.rowcount:
        return False
    log.warning("self-service: Katalogeintrag %s muss neu geprüft werden: %s", e["id"], reason)
    pg = _provider_of(e, v)
    who = (await _group_member_ids(pg) if pg else set()) or await _approver_user_ids(v) or await _admin_user_ids()
    await _inbox(who, f"Katalogeintrag „{e['title']}“ muss neu geprüft werden: {reason} Er ist bis dahin ausgeblendet. "
                      f"Prüfen und speichern unter {_STATE['prefix']}#catalog", f"wss:catalog:{e['id']}:review:{_now()}", v)
    return True


async def _check_entry(e: dict, v: dict, obj=None) -> Optional[str]:
    """Vertrauensprüfung für einen Eintrag; markiert ihn bei einer Abweichung (S03)."""
    if e.get("review_reason"):
        return e["review_reason"]
    obj = obj if obj is not None else await _object(e["item_type"], e["object_id"])
    reason = await _trust_issue(e, obj, v)
    if reason:
        await _flag_review(e, reason, v)
    return reason


async def _catalog_sweep(v: dict) -> int:
    """Stündlich: veröffentlichte Einträge gegen ihren geprüften Stand halten. Einträge ohne Stand
    (angelegt mit 2.0.0-phase1) übernehmen den aktuellen, sofern er vertrauenswürdig ist."""
    admins, metas, flagged = await _admin_user_ids(), await _conn_metas(), 0
    for e in await _cat_list():
        if e["status"] != "published" or e.get("review_reason"):
            continue
        obj = await _object(e["item_type"], e["object_id"])
        reason = await _trust_issue(e, obj, v, admins, metas)
        if reason:
            flagged += await _flag_review(e, reason, v)
        elif not e.get("baseline"):
            async with get_async_db_context() as db:
                await db.execute(update(T_CAT).where(T_CAT.c.id == e["id"], T_CAT.c.baseline.is_(None))
                                 .values(baseline=_baseline(e["item_type"], obj, "maintenance")))
                await db.commit()
    return flagged


async def _with_current_provider(recs: list[dict], v: dict) -> list[dict]:
    """Zugriffsanträge mit der aktuellen Anbietergruppe ihres Eintrags (S02, S05). Nur für die
    Rechteprüfung; in der Datenbank bleibt der Wert vom Antragszeitpunkt (Audit)."""
    ids = {(r.get("payload") or {}).get("catalog_id") for r in recs if r.get("kind") == "access"}
    if not ids:
        return recs
    entries = {e["id"]: e for e in await _cat_list() if e["id"] in ids}
    out = []
    for r in recs:
        if r.get("kind") == "access":
            p = r.get("payload") or {}
            r = {**r, "payload": {**p, "provider_group_id": _provider_of(entries.get(p.get("catalog_id")), v)}}
        out.append(r)
    return out


async def _open_access_requests(entry_id: str) -> list[dict]:
    return await _list(T.c.kind == "access", T.c.target_id == entry_id, T.c.status.in_(LIMIT_STATES), limit=500)


async def _states(user, entries: list[dict], member: set) -> dict[str, str]:
    """Stand je Eintrag für diese Person: added (Lesezugriff da), requested (Antrag offen) oder available."""
    from open_webui.models.access_grants import AccessGrants

    out = {e["id"]: "available" for e in entries}
    if not entries:
        return out
    open_ = await _list_light(T.c.user_id == user.id, T.c.kind.in_(("access", "connector")), T.c.status.in_(LIMIT_STATES),
                              limit=500)
    requested = {("access", r["target_id"]) if r["kind"] == "access" else ("connector", r["target_id"]) for r in open_}
    by_type: dict[str, list] = {}
    for e in entries:
        by_type.setdefault(e["item_type"], []).append(e)
    for item_type, es in by_type.items():
        if item_type == "connector":
            have = set()
            for e in es:
                conn = await _object("connector", e["object_id"])
                if conn is not None and await _conn_access(user, {**conn, "config": _conn_config(conn)}, member):
                    have.add(e["object_id"])
        else:
            try:  # eine Abfrage je Typ (Grants für Person, Gruppen, Teams und alle)
                have = set(await AccessGrants.get_accessible_resource_ids(
                    user.id, item_type, [e["object_id"] for e in es], "read", member))
            except Exception as ex:
                log.warning("self-service: Zugriffe auf %s nicht lesbar: %s", item_type, ex)
                have = set()
        for e in es:
            if e["object_id"] in have:
                out[e["id"]] = "added"
            elif ("access", e["id"]) in requested or (item_type == "connector" and ("connector", e["object_id"]) in requested):
                out[e["id"]] = "requested"
    return out


async def _object_details(user, item_type: str, object_id: str, obj, v: dict) -> dict:
    """Was die Details zum Objekt zeigen: Herkunft, genutzte Konnektoren und Datenquellen. Keine
    Systemprompts, keine Prompt-Texte, keine Zugangsdaten."""
    if obj is None:
        return {"exists": False}
    out = {"exists": True, "name": _object_name(item_type, obj)}
    if item_type == "model":
        meta = _dump(getattr(obj, "meta", None))
        conns = {}
        for idx, c in enumerate(await _connections()):
            conns[_conn_key(c, idx)[1]] = _conn_name(c, idx)
        out["base_model_id"] = getattr(obj, "base_model_id", None)
        out["connectors"] = [conns.get(t, t) for t in _model_tool_ids(obj)]
        out["knowledge"] = [(k.get("name") or k.get("id")) if isinstance(k, dict) else str(k) for k in meta.get("knowledge") or []]
        out["description"] = meta.get("description") or ""
    elif item_type == "prompt":
        out["command"] = "/" + str(getattr(obj, "command", "") or "").lstrip("/")
    elif item_type in ("skill", "knowledge"):
        out["description"] = getattr(obj, "description", "") or ""
    elif item_type == "tool":
        out["description"] = _dump(getattr(obj, "meta", None)).get("description") or ""
    elif item_type == "connector":
        entry = next((c for c in await _catalog(user, v) if c["key"] == object_id), None)
        if entry is not None:
            out.update({k: entry[k] for k in ("type", "auth_label", "personal_login", "description", "requestable",
                                              "not_requestable_reason")})
            out["meta"] = {k: entry["meta"].get(k, "") for k in ("route_label", "owner", "data_class", "notes")}
    return out


def _entry_public(e: dict, names: dict, state: Optional[str] = None, full: bool = False, maint: bool = False) -> dict:
    out = {k: e.get(k) for k in ("id", "item_type", "object_id", "title", "summary", "category", "tags", "version",
                                 "status", "updated_at")}
    out["type_label"] = ITEM_LABEL.get(e["item_type"], e["item_type"])
    pg = e.get("provider_group_id")
    out["provider"] = names.get(("group", pg), pg) if pg else None
    if full:
        out["description"] = e.get("description") or ""
    if state:
        out["state"] = state
    if maint:
        vis = e.get("visibility") or []
        base = e.get("baseline") or {}
        out["review_reason"] = e.get("review_reason")
        out["checked_at"] = base.get("at")
        out["provider_group_id"] = pg or ""
        out["visibility"] = vis
        out["visibility_names"] = ["alle"] if "*" in vis else [names.get(("group", g), g) for g in vis]
        out["created_by"], out["updated_by"], out["created_at"] = e.get("created_by"), e.get("updated_by"), e.get("created_at")
    return out
