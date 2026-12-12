"""Fingerabdruck freigegebener Objekte für die Drift-Erkennung (S03)."""

import hashlib
import json

from pydantic import BaseModel


DRIFT_IGNORE_META = {"profile_image_url", "description", "tags"}


def _dump(x) -> dict:
    if isinstance(x, BaseModel):
        return x.model_dump()
    return dict(x) if isinstance(x, dict) else {}


def _item_hash(target_type: str, item) -> str:
    if target_type == "model":
        data = {
            "base_model_id": getattr(item, "base_model_id", None),
            "params": _dump(getattr(item, "params", None)),
            "meta": {k: val for k, val in _dump(getattr(item, "meta", None)).items() if k not in DRIFT_IGNORE_META},
        }
    else:  # skill
        data = {"content": getattr(item, "content", None), "files": (getattr(item, "data", None) or {}).get("files")}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
