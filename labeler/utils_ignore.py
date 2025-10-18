import json, os
from pathlib import Path
from django.conf import settings

IGNORE_FILE = Path(settings.MEDIA_ROOT) / ".ignored_patients.json"

def _load():
    try:
        with open(IGNORE_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f).get("folders", []))
    except FileNotFoundError:
        return set()
    except Exception:
        return set()

def _save(names):
    IGNORE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(IGNORE_FILE, "w", encoding="utf-8") as f:
        json.dump({"folders": sorted(names)}, f, ensure_ascii=False, indent=2)

def get_ignored_folders():
    return _load()

def ignore_folder(name: str):
    names = _load()
    print(str)
    names.add(str(name))
    _save(names)

def unignore_folder(name: str):
    names = _load()
    names.discard(str(name))
    _save(names)
