"""A local library of landscape paintings, tagged by season.

Layout on disk (in Home Assistant's media folder, so it can be browsed in
Media > My media):

    /media/frame/library/
        index.json               one entry per painting with its tags
        winter/<name>.jpg        already cropped to 3840x2160
        spring/ summer/ autumn/ any/

"any" holds paintings with no clear season; they can appear in every season.
The library is filled from the museum collections (sources/museum.py) and
prefers dark, dramatic pieces. You can add, move or delete files by hand;
pictures not in the index are picked up from their folder name.
"""
import json
import logging
import os
import random
import re
import time
from io import BytesIO
from typing import Dict, List, Optional, Tuple

from sources import museum
from utils import history
from utils.utils import Utils

LIB_DIR = '/media/frame/library' if os.path.isdir('/media') else './library'
INDEX_PATH = os.path.join(LIB_DIR, 'index.json')
FOLDERS = ('winter', 'spring', 'summer', 'autumn', 'any')
LIB_VERSION = 3  # libraries built with older tagging rules are cleared and rebuilt

last_meta: Dict = {}


def _slug(text: str) -> str:
    text = re.sub(r'[^\w\s-]', '', text, flags=re.UNICODE).strip()
    return re.sub(r'[\s_]+', '-', text)[:80] or 'untitled'


def load_index() -> Dict[str, Dict]:
    try:
        with open(INDEX_PATH, 'r') as f:
            data = json.load(f)
        items = {e['file']: e for e in data.get('items', [])}
    except (OSError, ValueError, KeyError):
        items = {}
    # Pick up files added, moved or removed by hand.
    present = {}
    for folder in FOLDERS:
        d = os.path.join(LIB_DIR, folder)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if not f.lower().endswith(('.jpg', '.jpeg', '.png')):
                continue
            rel = f'{folder}/{f}'
            e = items.get(rel)
            if e is None:
                # moved between folders by hand: keep metadata, follow the folder
                e = next((dict(v) for v in items.values() if os.path.basename(v['file']) == f), None) \
                    or {'title': os.path.splitext(f)[0].replace('-', ' '), 'artist': '', 'mood': 0.5}
                e['file'] = rel
            e['season'] = folder
            present[rel] = e
    return present


def save_index(items: Dict[str, Dict]) -> None:
    os.makedirs(LIB_DIR, exist_ok=True)
    data = {'version': LIB_VERSION, 'updated': time.strftime('%Y-%m-%d %H:%M'),
            'counts': {f: sum(1 for e in items.values() if e['season'] == f) for f in FOLDERS},
            'items': sorted(items.values(), key=lambda e: (e['season'], -e.get('mood', 0)))}
    tmp = INDEX_PATH + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, INDEX_PATH)


def _reset_if_outdated() -> None:
    try:
        with open(INDEX_PATH, 'r') as f:
            version = json.load(f).get('version', 1)
    except (OSError, ValueError):
        return  # no library yet
    if version >= LIB_VERSION:
        return
    logging.info('Library: built with older season rules, clearing it to rebuild')
    for folder in FOLDERS:
        d = os.path.join(LIB_DIR, folder)
        if os.path.isdir(d):
            for f in os.listdir(d):
                if '--' in f and f.lower().endswith('.jpg'):  # only files the builder made
                    os.remove(os.path.join(d, f))
    os.remove(INDEX_PATH)


BUILDER_NAME = re.compile(r'--(aic|cma|met)\d+\.jpg$')


def _relabel_commons() -> None:
    """Give library pieces from Wikimedia Commons their proper titles (older builds used
    file names)."""
    items = load_index()
    todo = {int(e['key'][3:]): rel for rel, e in items.items()
            if (e.get('key') or '').startswith('wc:') and (not e.get('labelled') or '<' in (e.get('title') or ''))}
    if not todo:
        return
    labels = museum.commons_labels(list(todo))
    for pid, rel in todo.items():
        if pid in labels:
            t, a = labels[pid]
            items[rel].update({'title': t or items[rel]['title'], 'artist': a or items[rel]['artist'],
                               'labelled': True})
    save_index(items)
    logging.info(f'Library: refreshed titles for {len(labels)} Commons paintings')


def _remove_orphans(keep_titles: Optional[List[str]] = None) -> None:
    """Delete builder-made files with no metadata (left by an interrupted build), and
    pieces that fail the current people/animal rules unless you asked to keep them."""
    items = load_index()
    removed = 0
    keep_low = [t.lower() for t in keep_titles or []]
    seen_titles: set = set()
    for rel, e in sorted(items.items(), key=lambda kv: not kv[1].get('keep')):
        kept = e.get('keep') or any(t in (e.get('title') or '').lower() for t in keep_low)
        failed_rules = bool(e.get('key')) and not kept and (
            museum._has_any(e.get('title', ''), museum.PEOPLE_WORDS + museum.ANIMAL_SUBJECTS)
            or museum.text_verdict({'key': e['key'], 'title': e.get('title', ''), 'artist': e.get('artist', ''),
                                    'text': e.get('title', ''), 'tags': [], 'ratio': None}) == 'copy or follower')
        if not failed_rules and e.get('key'):
            nt = museum.same_key(e.get('title', ''), e.get('artist', ''))
            if nt and nt in seen_titles and not kept:
                failed_rules = True          # same painting twice
            seen_titles.add(nt)
        if (not e.get('key') or failed_rules) and BUILDER_NAME.search(rel):
            try:
                os.remove(os.path.join(LIB_DIR, rel))
                removed += 1
            except OSError:
                pass
            items.pop(rel)
    if removed:
        logging.info(f'Library: removed {removed} files (leftovers, or pieces that fail the current rules)')
        save_index(items)


def counts() -> Dict[str, int]:
    items = load_index()
    return {f: sum(1 for e in items.values() if e['season'] == f) for f in FOLDERS}


def _add(items: Dict[str, Dict], rec: Dict, keep: bool = False) -> bool:
    rec = dict(rec, title=re.sub(r'\s*<.*$', '', rec.get('title') or '').strip() or 'Untitled')
    nt = museum.same_key(rec.get('title', ''), rec.get('artist', ''))
    if not keep and len(nt) > 4 and any(museum.same_key(e.get('title', ''), e.get('artist', '')) == nt
                                         for e in items.values()):
        logging.info(f"Library: skipping \"{rec['title']}\", already have it")
        return False
    data = museum.download_full(rec)
    if data is None:
        return False
    try:
        framed = Utils.resize_and_crop_image(data)
    except Exception as e:
        logging.info(f"Library: could not process {rec['title']}: {e}")
        return False
    folder = rec['season'] if rec['season'] in FOLDERS else 'any'
    name = f"{_slug(rec['title'])}--{_slug(rec['artist'])}--{rec['key'].replace(':', '')}.jpg"
    os.makedirs(os.path.join(LIB_DIR, folder), exist_ok=True)
    with open(os.path.join(LIB_DIR, folder, name), 'wb') as f:
        f.write(framed.getvalue())
    rel = f'{folder}/{name}'
    items[rel] = {'file': rel, 'key': rec['key'], 'title': rec['title'],
                  'artist': rec['artist'], 'date': rec.get('date', ''),
                  'source': rec['source'], 'page': rec.get('page', ''),
                  'season': folder, 'mood': rec['mood'], 'moody': rec['moody'],
                  'brightness': rec['stats']['lum'], 'keep': keep, 'labelled': True}
    save_index(items)
    logging.info(f"Library + [{folder}] \"{rec['title']}\" by {rec['artist']}{' (kept by request)' if keep else ''}")
    return True


def build(total: int = 300, moody: bool = True, max_minutes: int = 120,
          keep_titles: Optional[List[str]] = None) -> Dict[str, int]:
    """Fill the library up to `total` paintings.

    Each season gets up to a fifth of the total (seasonal landscapes without people
    are scarce, so these usually come up short); the "any" folder fills the rest.
    Titles in `keep_titles` are added even if they break the people/animal rules.
    """
    deadline = time.time() + max_minutes * 60
    keep_titles = [t.strip() for t in (keep_titles or []) if t.strip()]
    _reset_if_outdated()
    _relabel_commons()
    _remove_orphans(keep_titles)
    items = load_index()
    have_keys = {e.get('key') for e in items.values() if e.get('key')}
    added = 0

    for title in keep_titles:
        if any(title.lower() in (e.get('title') or '').lower() for e in items.values()):
            continue
        rec = museum.find_by_title(title)
        if rec and rec['key'] not in have_keys and _add(items, rec, keep=True):
            have_keys.add(rec['key'])
            added += 1
        elif not rec:
            logging.warning(f'Library: could not find "{title}" at the museums')

    # The current season (by date) gets a third of the library and is searched first.
    now = museum.current_season()
    order = [now] + [x for x in ('winter', 'autumn', 'spring', 'summer') if x != now] + ['any']
    for season in order:
        have = sum(1 for e in items.values() if e['season'] == season)
        cap = total // 3 if season == now else max(5, total // 6)
        need = (total - len(items)) if season == 'any' else min(cap - have, total - len(items))
        if need <= 0:
            continue
        logging.info(f'Library: looking for {need} {season} paintings...')
        picks = museum.find(season, moody, [], exclude=have_keys, want=need,
                            max_checks=need * 20, allow_any_season=False)
        if len(picks) < need and moody:
            logging.info(f'Library: only {len(picks)} moody {season} pieces, adding some brighter ones')
            picks += museum.find(season, False, [], exclude=have_keys | {p['key'] for p in picks},
                                 want=need - len(picks), max_checks=need * 10, allow_any_season=False)
        for rec in picks:
            if time.time() > deadline:
                logging.warning('Library: time limit reached, run "Build library" again to continue')
                return counts()
            if rec['key'] in have_keys:
                continue
            if _add(items, rec):
                have_keys.add(rec['key'])
                added += 1
    c = counts()
    logging.info(f'Library ready: {added} added, now {c} ({sum(c.values())} total)')
    return c


# --------------------------------------------------------------------------- source interface

def get_image_url(args):
    global last_meta
    items = load_index()
    if not items:
        logging.warning('The landscape library is empty. Press "Build library" on the dashboard first.')
        return None
    theme_season, keywords = museum.parse_theme(getattr(args, 'theme', '') or '')
    season = (getattr(args, 'season', '') or '').lower()
    if season in ('', 'auto'):
        season = theme_season or museum.current_season()
    moody = bool(getattr(args, 'moody', False))

    if season == 'any':
        pool = list(items.values())
    else:
        exact = [e for e in items.values() if e['season'] == season]
        anys = [e for e in items.values() if e['season'] == 'any']
        # Mostly true-to-season pieces, sometimes a season-less one for variety.
        pool = exact if exact and (random.random() < 0.75 or not anys) else (anys or exact)
    if moody:
        # Only narrow to the dark pieces when there are enough of them to rotate through;
        # otherwise favour them by ordering instead of excluding the rest.
        dark = [e for e in pool if e.get('moody', True)]
        if len(dark) >= 6:
            pool = dark
        else:
            pool = sorted(pool, key=lambda e: -e.get('mood', 0))[:max(6, len(dark))]
    if keywords:
        hits = [e for e in pool if museum._has_any(f"{e.get('title', '')} {e.get('artist', '')}", keywords)]
        pool = hits or pool
    if not pool:
        logging.warning(f'No library paintings for {season}')
        return None

    keys = [f"lib:{e['file']}" for e in pool]
    fresh = history.unseen(keys)
    if not fresh:
        history.forget(keys)
        fresh = keys
    pick = random.choice(fresh)
    e = items[pick[4:]]
    last_meta = {'key': e.get('key') or pick, 'source': f"Library ({e.get('source', 'local')})",
                 'title': e.get('title'), 'artist': e.get('artist'), 'date': e.get('date', ''),
                 'season': e['season'], 'page': e.get('page', ''), 'mood': e.get('mood')}
    logging.info(f"Library pick [{e['season']}]: \"{e.get('title')}\" by {e.get('artist')} "
                 f"({len(fresh)} unseen of {len(keys)})")
    return pick


def get_image(args, image_url) -> Tuple[Optional[BytesIO], Optional[str]]:
    path = os.path.join(LIB_DIR, image_url[4:])
    try:
        with open(path, 'rb') as f:
            data = BytesIO(f.read())
    except OSError as e:
        logging.error(f'Library file missing: {e}')
        return None, None
    history.mark(image_url)
    return data, 'JPEG'
