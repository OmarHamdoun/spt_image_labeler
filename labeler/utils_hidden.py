# utils_hidden.py
import json, os
from django.conf import settings

HIDDEN_FILE = os.path.join(settings.MEDIA_ROOT, ".hidden_patients.json")

def _load():
    try:
        with open(HIDDEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(map(int, data.get("ids", [])))
    except FileNotFoundError:
        return set()
    except Exception:
        return set()

def _save(ids):
    os.makedirs(settings.MEDIA_ROOT, exist_ok=True)
    with open(HIDDEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"ids": sorted(ids)}, f)

def get_hidden_ids():
    return _load()

def hide_id(pk: int):
    ids = _load(); ids.add(int(pk)); _save(ids)

def unhide_id(pk: int):
    ids = _load(); ids.discard(int(pk)); _save(ids)
