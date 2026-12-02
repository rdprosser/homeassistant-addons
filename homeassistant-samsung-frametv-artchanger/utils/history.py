"""Persistent record of what has been shown, so pieces are not repeated.

Lives in /data (the add-on's persistent storage), so it survives restarts
and add-on updates.
"""
import json
import logging
import os
import time
from typing import Dict, Iterable, List

DATA_DIR = '/data' if os.path.isdir('/data') else '.'
HISTORY_PATH = os.path.join(DATA_DIR, 'history.json')


def _load() -> Dict[str, float]:
    try:
        with open(HISTORY_PATH, 'r') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, float]) -> None:
    try:
        tmp = HISTORY_PATH + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(data, f)
        os.replace(tmp, HISTORY_PATH)
    except OSError as e:
        logging.warning(f'Could not save history: {e}')


def seen(key: str) -> bool:
    return key in _load()


def mark(key: str) -> None:
    data = _load()
    data[key] = time.time()
    _save(data)


def unseen(keys: Iterable[str]) -> List[str]:
    data = _load()
    return [k for k in keys if k not in data]


def least_recent(keys: Iterable[str]) -> List[str]:
    """Keys ordered from never/longest-ago shown to most recently shown."""
    data = _load()
    return sorted(keys, key=lambda k: data.get(k, 0.0))


def forget(keys: Iterable[str]) -> None:
    data = _load()
    for k in keys:
        data.pop(k, None)
    _save(data)
