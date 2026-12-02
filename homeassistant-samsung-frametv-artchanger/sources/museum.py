"""Landscape paintings from museum open-access collections.

Sources (all public domain / CC0, no API keys):
  * Art Institute of Chicago  - api.artic.edu
  * Cleveland Museum of Art   - openaccess-api.clevelandart.org
  * The Met                   - collectionapi.metmuseum.org

Only paintings are used, only wide (landscape-orientation) ones, and pieces
whose title, subject tags or description mention people are skipped. Each
candidate's thumbnail is measured so that dark, dramatic pieces can be
preferred ("moody") and so that a season can be guessed when the museum's
own text does not name one.
"""
import json
import logging
import os
import random
import re
import time
from datetime import date
from io import BytesIO
from typing import Dict, List, Optional, Tuple

import requests
from PIL import Image, ImageStat

from utils import history

UA = {'User-Agent': 'frametv-artchanger (Home Assistant add-on)',
      'AIC-User-Agent': 'frametv-artchanger (Home Assistant add-on)'}
DATA_DIR = '/data' if os.path.isdir('/data') else '.'
POOL_PATH = os.path.join(DATA_DIR, 'museum_pool.json')
VERDICT_PATH = os.path.join(DATA_DIR, 'museum_verdicts.json')
POOL_MAX_AGE = 14 * 24 * 3600
VERDICT_VERSION = 5   # bump when the rules change, so pieces are judged again
POOL_VERSION = 5

MIN_RATIO, MAX_RATIO = 1.25, 2.3
SEASONS = ('winter', 'spring', 'summer', 'autumn')

PEOPLE_WORDS = [
    'figure', 'figures', 'man', 'men', 'woman', 'women', 'people', 'person', 'persons', 'child',
    'children', 'boy', 'boys', 'girl', 'girls', 'peasant', 'peasants', 'shepherd', 'shepherdess',
    'hunter', 'hunters', 'skater', 'skaters', 'skating', 'fisherman', 'fishermen', 'fisherfolk',
    'traveler', 'travelers', 'traveller', 'travellers', 'family', 'portrait', 'saint', 'st.',
    'virgin', 'christ', 'madonna', 'holy', 'nymph', 'nymphs', 'bather', 'bathers', 'bathing',
    'couple', 'lady', 'ladies', 'gentleman', 'soldier', 'soldiers', 'crowd', 'procession',
    'picnic', 'harvesters', 'gleaners', 'cowherd', 'horseman', 'horsemen', 'rider', 'riders',
    'wedding', 'dance', 'dancers', 'flight into egypt', 'tobias', 'diana', 'venus', 'apollo',
    'mercury', 'jupiter', 'hagar', 'abraham', 'moses', 'cavalier', 'cavaliers', 'monk', 'monks',
    'hermit', 'pilgrim', 'pilgrims', 'sportsmen', 'battle', 'market', 'festival',
    'staffage', 'self-portrait', 'washerwomen', 'laundresses', 'milkmaid', 'herdsman',
    'woodcutter', 'woodcutters', 'reapers', 'mowers', 'painter sketching', 'still life',
    'interior', 'flowers in a vase', 'sports', 'sport', 'whaling', 'whalers', 'incident',
    'school', 'schoolhouse', 'school house', 'hunt', 'hunting', 'sledding', 'games', 'fete',
    'kermis', 'carnival', 'regatta', 'parade', 'encampment', 'camp', 'gathering', 'ferry',
    'boating party', 'skate', 'skates', 'children', 'playing', 'party', 'scene of', 'incident of',
    'trappers', 'indians', 'emigrants', 'pioneers', 'sleighing', 'coasting', 'harvest home',
    'haymaking', 'farmer', 'farmers', 'fishing', 'action', 'naval', 'fleet', 'warship',
    'vinterliv', 'winterliv', 'ijsvermaak', 'schaatsers', 'eisläufer', 'gloomy day', 'düstere tag',
    'dutch town', 'village street', 'town',
]
# Descriptions talk about the artist's life ("his father", "the painter"), so only
# words that describe what is depicted are checked there.
PEOPLE_DEPICTED = [
    'figure', 'figures', 'people', 'peasant', 'peasants', 'shepherd', 'shepherdess', 'hunters',
    'skaters', 'fishermen', 'fisherfolk', 'travelers', 'travellers', 'bathers', 'crowd',
    'procession', 'picnic', 'harvesters', 'gleaners', 'horsemen', 'riders', 'villagers',
    'workers', 'laborers', 'labourers', 'women', 'men and women', 'a man', 'a woman',
    'two men', 'two women', 'children', 'a boy', 'a girl', 'couple', 'soldiers', 'family',
    'staffage', 'strollers', 'promenade',
]
AIC_PEOPLE_SUBJECTS = ['men', 'women', 'children', 'figures', 'people', 'portraits',
                       'figure studies', 'religion', 'Christianity', 'mythology', 'genre scenes',
                       'couples', 'families', 'figure']

MOODY_WORDS = ['storm', 'stormy', 'tempest', 'thunder', 'thunderstorm', 'night', 'nocturne',
               'moonlight', 'moonlit', 'moon', 'moonrise', 'twilight', 'dusk', 'evening',
               'sunset', 'gloom', 'gloomy', 'mist', 'misty', 'fog', 'foggy', 'rain', 'squall',
               'gale', 'wind', 'windy', 'dark', 'shadow', 'shadows', 'ruin', 'ruins', 'cliff',
               'cliffs', 'waterfall', 'torrent', 'gorge', 'ravine', 'wreck', 'shipwreck',
               'lightning', 'clouds', 'cloudy', 'overcast', 'grey', 'gray', 'wild', 'wilderness',
               'mountain', 'mountains', 'alps', 'glacier', 'sea', 'seascape', 'coast', 'surf',
               'wave', 'waves', 'autumn evening', 'winter evening', 'dawn', 'sunrise']

SEASON_WORDS = {
    'winter': ['winter', 'wintry', 'snow', 'snowy', 'snowfall', 'frost', 'frosty', 'ice', 'icy',
               'frozen', 'sleigh', 'december', 'january', 'february', 'christmas', 'hoarfrost'],
    'spring': ['spring', 'springtime', 'blossom', 'blossoms', 'blossoming', 'orchard in bloom',
               'april', 'flowering', 'thaw', 'budding', 'apple trees in bloom'],
    'summer': ['summer', 'summertime', 'haystack', 'haystacks', 'wheat', 'wheatfield', 'poppies',
               'poppy', 'june', 'july', 'august', 'midsummer', 'hay', 'meadow in summer'],
    'autumn': ['autumn', 'autumnal', 'harvest', 'october', 'november', 'september',
               'autumn foliage', 'falling leaves', 'indian summer'],
}

ANIMAL_SUBJECTS = ['lion', 'lioness', 'tiger', 'leopard', 'dog', 'hound', 'cat', 'parrot', 'horse',
                   'stallion', 'mare', 'bull', 'ox', 'sheep', 'deer', 'stag', 'fox', 'bird', 'birds',
                   'game', 'still life', 'fruit', 'flowers', 'bouquet', 'cow', 'cattle', 'goose',
                   'geese', 'oies', 'study of a', 'cotton', 'boar', 'boars', 'wolf', 'wolves', 'wild im',
                   'hare', 'rabbit', 'pheasant', 'crows', 'ravens', 'magpie']
LANDSCAPE_WORDS = ['landscape', 'view', 'valley', 'river', 'lake', 'mountain', 'forest', 'woods',
                   'sea', 'coast', 'harbor', 'harbour', 'field', 'meadow', 'hills', 'storm',
                   'moonlight', 'sunset', 'marsh', 'pond', 'waterfall', 'trees', 'road', 'village',
                   'shore', 'bay', 'canyon', 'cliff', 'glacier', 'snow', 'winter', 'autumn', 'dunes']


# --------------------------------------------------------------------------- helpers

def _words(text: str) -> set:
    return set(re.findall(r"[a-z][a-z.'-]*", (text or '').lower()))


def _has_any(text: str, phrases: List[str]) -> bool:
    low = (text or '').lower()
    words = _words(low)
    for p in phrases:
        if ' ' in p or '.' in p:
            if p in low:
                return True
        elif p in words or p + 's' in words or p + 'es' in words:
            return True
    return False


def _load_json(path: str, default):
    try:
        with open(path, 'r') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path: str, data) -> None:
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError as e:
        logging.warning(f'Could not save {path}: {e}')


def _get(url, **kw):
    kw.setdefault('timeout', 30)
    kw.setdefault('headers', UA)
    return requests.get(url, **kw)


def current_season(today: Optional[date] = None) -> str:
    m = (today or date.today()).month
    if m in (12, 1, 2):
        return 'winter'
    if m in (3, 4, 5):
        return 'spring'
    if m in (6, 7, 8):
        return 'summer'
    return 'autumn'


def parse_theme(theme: str) -> Tuple[Optional[str], List[str]]:
    """Split a theme like "winter, storm" into a season and other keywords."""
    season = None
    keywords: List[str] = []
    for part in re.split(r'[,;]+', theme or ''):
        part = part.strip().lower()
        if not part or part in ('random', 'none', 'unknown', 'unavailable', 'auto', 'any'):
            continue
        hit = None
        if part in ('fall', 'autumn'):
            hit = 'autumn'
        else:
            for s, words in SEASON_WORDS.items():
                if part == s or part in words[:3]:
                    hit = s
                    break
        if hit and season is None:
            season = hit
        elif part not in SEASONS:
            keywords.append(part)
    return season, keywords


# --------------------------------------------------------------------------- candidate pools

def _aic_pool() -> List[Dict]:
    out = []
    body = {
        'query': {'bool': {
            'must': [
                {'term': {'is_public_domain': True}},
                {'term': {'artwork_type_title.keyword': 'Painting'}},
                {'exists': {'field': 'image_id'}},
            ],
            'should': [
                {'match': {'subject_titles': 'landscapes'}},
                {'match': {'title': 'landscape'}},
                {'match': {'term_titles': 'landscapes'}},
                {'match': {'subject_titles': 'seascapes'}},
                {'match': {'subject_titles': 'winter'}},
                {'match': {'subject_titles': 'snow'}},
                {'match': {'subject_titles': 'autumn'}},
                {'match': {'subject_titles': 'spring'}},
                {'match': {'subject_titles': 'summer'}},
                {'match': {'title': 'winter snow autumn spring summer'}},
            ],
            'minimum_should_match': 1,
            'must_not': [{'terms': {'subject_titles.keyword': AIC_PEOPLE_SUBJECTS}}],
        }},
        'fields': ['id', 'title', 'artist_title', 'date_display', 'image_id', 'subject_titles',
                   'term_titles', 'thumbnail', 'style_titles', 'department_title'],
        'limit': 100,
    }
    for page in range(1, 11):
        body['page'] = page
        try:
            r = requests.post('https://api.artic.edu/api/v1/artworks/search', json=body,
                              headers=UA, timeout=30)
            r.raise_for_status()
            j = r.json()
        except (requests.RequestException, ValueError) as e:
            logging.warning(f'Art Institute of Chicago search failed: {e}')
            break
        for a in j.get('data') or []:
            th = a.get('thumbnail') or {}
            w, h = th.get('width'), th.get('height')
            if not a.get('image_id') or not w or not h:
                continue
            if a.get('department_title') not in ('Painting and Sculpture of Europe', 'Arts of the Americas'):
                continue
            text = ' '.join([a.get('title') or '', ' '.join(a.get('subject_titles') or []),
                             ' '.join(a.get('term_titles') or []), th.get('alt_text') or ''])
            iid = a['image_id']
            out.append({
                'key': f"aic:{a['id']}", 'source': 'Art Institute of Chicago',
                'title': a.get('title') or 'Untitled', 'artist': a.get('artist_title') or 'Unknown artist',
                'date': a.get('date_display') or '', 'ratio': round(w / h, 3), 'text': text,
                'tags': [t.lower() for t in (a.get('subject_titles') or [])],
                'thumb': f'https://www.artic.edu/iiif/2/{iid}/full/400,/0/default.jpg',
                'images': [f'https://www.artic.edu/iiif/2/{iid}/full/{s},/0/default.jpg'
                           for s in (3000, 1686, 843)],
                'page': f"https://www.artic.edu/artworks/{a['id']}",
            })
        if page >= (j.get('pagination') or {}).get('total_pages', 0):
            break
    logging.info(f'Art Institute of Chicago: {len(out)} landscape paintings')
    return out


def _cma_pool() -> List[Dict]:
    out = []
    seen_ids = set()
    for q in ('landscape', 'seascape', 'view', 'storm', 'moonlight', 'winter', 'snow', 'autumn',
              'spring', 'summer', 'river', 'mountains', 'sunset', 'evening', 'coast'):
        for skip in range(0, 1000, 100):
            try:
                r = _get('https://openaccess-api.clevelandart.org/api/artworks/',
                         params={'type': 'Painting', 'cc0': 1, 'has_image': 1, 'q': q,
                                 'limit': 100, 'skip': skip})
                r.raise_for_status()
                j = r.json()
            except (requests.RequestException, ValueError) as e:
                logging.warning(f'Cleveland Museum of Art search failed: {e}')
                break
            data = j.get('data') or []
            for a in data:
                if a.get('id') in seen_ids:
                    continue
                seen_ids.add(a.get('id'))
                dept = a.get('department') or ''
                if dept not in ('European Painting and Sculpture', 'American Painting and Sculpture'):
                    continue
                imgs = a.get('images') or {}
                pr = imgs.get('print') or {}
                web = imgs.get('web') or {}
                try:
                    w, h = float(pr.get('width')), float(pr.get('height'))
                except (TypeError, ValueError):
                    continue
                if not pr.get('url') or not h:
                    continue
                creators = a.get('creators') or []
                artist = (creators[0].get('description') if creators else '') or 'Unknown artist'
                artist = re.sub(r'\s*\(.*$', '', artist)
                text = ' '.join([a.get('title') or '', a.get('description') or '',
                                 a.get('did_you_know') or ''])
                text = re.sub(r'<[^>]+>', ' ', text)
                out.append({
                    'key': f"cma:{a['id']}", 'source': 'Cleveland Museum of Art',
                    'title': a.get('title') or 'Untitled', 'artist': artist,
                    'date': a.get('creation_date') or '', 'ratio': round(w / h, 3), 'text': text,
                    'tags': [], 'thumb': web.get('url') or pr['url'], 'images': [pr['url']],
                    'page': a.get('url') or '',
                })
            if len(data) < 100:
                break
    logging.info(f'Cleveland Museum of Art: {len(out)} paintings')
    return out


def _met_pool() -> List[Dict]:
    """The Met's search only returns ids; details are fetched when a piece is considered."""
    out = []
    ids: Dict[int, set] = {}
    for dept in (11, 1):  # European Paintings, The American Wing
        for q in ('landscape', 'seascape', 'view of', 'winter', 'snow', 'autumn', 'spring',
                  'summer', 'storm', 'moonlight'):
            for offset in range(0, 2000, 100):
                try:
                    r = _get('https://collectionapi.metmuseum.org/public/collection/v1.1/search',
                             params={'hasImages': 'true', 'departmentId': dept, 'q': q,
                                     'limit': 100, 'offset': offset})
                    r.raise_for_status()
                    j = r.json()
                except (requests.RequestException, ValueError) as e:
                    logging.warning(f'The Met search failed: {e}')
                    break
                batch = j.get('objectIDs') or []
                for oid in batch:
                    ids.setdefault(oid, set()).add(q)
                if len(batch) < 100:
                    break
    for oid, qs in ids.items():
        out.append({'key': f'met:{oid}', 'source': 'The Met', 'lazy': True, 'hint': ' '.join(sorted(qs))})
    logging.info(f'The Met: {len(out)} candidates')
    return out


def _resolve_met(c: Dict) -> Optional[Dict]:
    oid = c['key'].split(':', 1)[1]
    try:
        r = _get(f'https://collectionapi.metmuseum.org/public/collection/v1/objects/{oid}')
        r.raise_for_status()
        o = r.json()
    except (requests.RequestException, ValueError):
        return {'error': True}
    if not o.get('isPublicDomain') or not o.get('primaryImage'):
        return None
    if 'painting' not in (o.get('classification') or o.get('objectName') or '').lower():
        return None
    ratio = None
    for m in o.get('measurements') or []:
        em = m.get('elementMeasurements') or {}
        if em.get('Width') and em.get('Height'):
            ratio = round(em['Width'] / em['Height'], 3)
            break
    tags = [t.get('term', '').lower() for t in (o.get('tags') or []) if isinstance(t, dict)]
    return {
        'key': c['key'], 'source': 'The Met', 'title': o.get('title') or 'Untitled',
        'artist': o.get('artistDisplayName') or 'Unknown artist', 'date': o.get('objectDate') or '',
        'ratio': ratio, 'text': ' '.join([o.get('title') or '', ' '.join(tags)]), 'tags': tags,
        'thumb': o.get('primaryImageSmall') or o['primaryImage'], 'images': [o['primaryImage']],
        'page': o.get('objectURL') or '',
    }


COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
COMMONS_UA = {'User-Agent': 'frametv-artchanger/1.3 (Home Assistant add-on; https://github.com/rdprosser/homeassistant-addons)'}
# Category -> season it implies (None = no season). Winter first: it is searched deepest.
COMMONS_ROOTS = [
    ('Winter landscape paintings', 'winter'), ('Paintings of snowscapes', 'winter'),
    ('Paintings of winter', 'winter'),
    ('Autumn landscape paintings', 'autumn'), ('Spring landscape paintings', 'spring'),
    ('Summer landscape paintings', 'summer'), ('Night landscape paintings', None),
    ('Moonlight in paintings', None), ('Storms in art', None),
]
COMMONS_SKIP_CATS = ['people', 'massacre', 'census', 'adoration', 'allegor', 'cityscape', 'city',
                     'skating', 'skater', 'hunter', 'sleigh', 'battle', 'calendar', 'christmas night',
                     'arcimboldo', 'magi', 'nativity', 'brooklyn', 'street', 'town', 'ice cutters',
                     'minister', 'struggle', 'wolf', 'loup', 'deer', 'rehe', 'elefant', 'horse',
                     'bal', 'déluge', 'deluge', 'innocents', 'surikov', 'persia', 'perse']


def _commons_get(params: Dict) -> Dict:
    params = dict(params, format='json', formatversion=2)
    r = requests.get(COMMONS_API, params=params, headers=COMMONS_UA, timeout=40)
    r.raise_for_status()
    return r.json()


def _commons_subcats(cat: str) -> List[str]:
    out, cont = [], {}
    while True:
        j = _commons_get({'action': 'query', 'list': 'categorymembers', 'cmtitle': f'Category:{cat}',
                          'cmtype': 'subcat', 'cmlimit': 500, **cont})
        out += [m['title'][len('Category:'):] for m in j.get('query', {}).get('categorymembers', [])]
        if 'continue' not in j:
            return out
        cont = j['continue']


def _clean_commons_title(file_title: str) -> Tuple[str, str]:
    name = re.sub(r'^File:', '', file_title)
    name = re.sub(r'\.(jpe?g|png|tiff?)$', '', name, flags=re.I)
    name = re.sub(r'\s*[-–]\s*(Google Art Project|WGA\d+|DIG\d+|Nationalmuseum|Nasjonalmuseet).*$', '', name)
    parts = [p.strip() for p in re.split(r'\s+[-–]\s+', name) if p.strip()]
    if len(parts) >= 2:
        return parts[1], parts[0]          # "Artist - Title"
    return name, ''


def _commons_label(html: str) -> str:
    """English title from Commons' ObjectName (its 'label QS:Len,"..."' marker), else the
    plain text before any label marker."""
    text = re.sub(r'<[^>]+>', ' ', html or '')
    m = re.search(r'QS:Len,"([^"]+)"', text)
    if m:
        return re.sub(r'\s+', ' ', m.group(1)).strip()
    text = re.split(r'label QS:', text)[0]
    text = re.sub(r'^\s*\w+:\s*', '', text.strip())  # drop a leading "Dutch:" etc.
    return re.sub(r'\s+', ' ', text).strip()[:120]


def _commons_artist(html: str) -> str:
    text = re.sub(r'<[^>]+>', ' ', html or '')
    text = re.split(r'\(|\n|Description|Date of birth|\s{3,}', text.strip())[0]
    text = re.sub(r'\s+', ' ', text).strip(' ,;')
    if not text or len(text) > 60 or re.search(r'unknown|anonymous', text, re.I):
        return ''
    return text


def commons_labels(pageids: List[int]) -> Dict[int, Tuple[str, str]]:
    """Current (title, artist) for Commons files, from their metadata."""
    out: Dict[int, Tuple[str, str]] = {}
    for i in range(0, len(pageids), 50):
        try:
            j = _commons_get({'action': 'query', 'pageids': '|'.join(str(p) for p in pageids[i:i + 50]),
                              'prop': 'imageinfo', 'iiprop': 'extmetadata',
                              'iiextmetadatafilter': 'Artist|ObjectName'})
        except (requests.RequestException, ValueError):
            continue
        for p in j.get('query', {}).get('pages', []):
            meta = ((p.get('imageinfo') or [{}])[0].get('extmetadata') or {})
            title = _commons_label((meta.get('ObjectName') or {}).get('value', ''))
            artist = _commons_artist((meta.get('Artist') or {}).get('value', ''))
            ft, fa = _clean_commons_title(p.get('title', ''))
            out[p['pageid']] = (title or ft, artist or fa)
    return out


def _commons_files(cat: str, season: Optional[str], seen: set, out: List[Dict]) -> None:
    cont = {}
    while True:
        j = _commons_get({'action': 'query', 'generator': 'categorymembers', 'gcmtitle': f'Category:{cat}',
                          'gcmtype': 'file', 'gcmlimit': 50, 'prop': 'imageinfo|categories',
                          'iiprop': 'url|size|extmetadata', 'iiurlwidth': 400, 'cllimit': 'max',
                          'clshow': '!hidden',
                          'iiextmetadatafilter': 'LicenseShortName|Artist|DateTimeOriginal|ObjectName', **cont})
        for p in j.get('query', {}).get('pages', []):
            pid = p.get('pageid')
            ii = (p.get('imageinfo') or [{}])[0]
            if not pid or pid in seen or not ii.get('url'):
                continue
            seen.add(pid)
            w, h = ii.get('width') or 0, ii.get('height') or 0
            if w < 1500 or not h:
                continue                    # too small to look good on a 4K screen
            meta = ii.get('extmetadata') or {}
            lic = (meta.get('LicenseShortName') or {}).get('value', '')
            if not re.search(r'public domain|\bPD\b|PD-|CC0', lic, re.I):
                continue
            title, artist = _clean_commons_title(p.get('title', ''))
            label = _commons_label((meta.get('ObjectName') or {}).get('value', ''))
            if label:
                title = label
            meta_artist = _commons_artist((meta.get('Artist') or {}).get('value', ''))
            if meta_artist:
                artist = meta_artist
            cats = [c['title'][len('Category:'):].lower() for c in p.get('categories') or []]
            if season and season not in ' '.join(cats):
                cats.append(f'{season} landscape paintings')
            orig = ii['url']
            thumb = ii.get('thumburl') or orig
            # Wikimedia asks apps to use its standard thumbnail sizes, not originals.
            sizes = [z for z in (3840, 2560, 1920) if z < w] or [1920]
            bigs = [re.sub(r'/((?:lossy-)?(?:page\d+-)?)\d+px-', lambda m: f'/{m.group(1)}{z}px-', thumb)
                    for z in sizes] if '/thumb/' in thumb else []
            date = re.sub(r'<[^>]+>', '', (meta.get('DateTimeOriginal') or {}).get('value', '')).strip()[:40]
            out.append({'key': f'wc:{pid}', 'source': 'Wikimedia Commons', 'title': title,
                        'artist': artist or 'Unknown artist', 'date': date, 'ratio': round(w / h, 3),
                        'text': title + ' ' + ' '.join(cats), 'tags': cats, 'thumb': thumb,
                        'images': bigs[:2] or [orig],
                        'page': ii.get('descriptionurl') or ''})
        if 'continue' not in j:
            return
        cont = j['continue']


def _commons_pool() -> List[Dict]:
    out: List[Dict] = []
    seen_files: set = set()
    seen_cats: set = set()
    for root, season in COMMONS_ROOTS:
        queue = [(root, 0)]
        while queue:
            cat, depth = queue.pop(0)
            if cat in seen_cats:
                continue
            seen_cats.add(cat)
            try:
                _commons_files(cat, season, seen_files, out)
                if depth < (3 if season == 'winter' else 2):
                    for sub in _commons_subcats(cat):
                        if not any(w in sub.lower() for w in COMMONS_SKIP_CATS):
                            queue.append((sub, depth + 1))
            except (requests.RequestException, ValueError) as e:
                logging.warning(f'Wikimedia Commons: {cat}: {e}')
            if len(seen_cats) > 400:
                break
    logging.info(f'Wikimedia Commons: {len(out)} public-domain paintings ({len(seen_cats)} categories)')
    return out


def load_pool(force: bool = False) -> List[Dict]:
    cached = _load_json(POOL_PATH, {})
    if (not force and cached.get('items') and cached.get('v') == POOL_VERSION
            and time.time() - cached.get('built', 0) < POOL_MAX_AGE):
        return cached['items']
    logging.info('Building the museum landscape list (takes a minute, then cached for two weeks)...')
    items: List[Dict] = []
    for fn in (_commons_pool, _aic_pool, _cma_pool, _met_pool):
        try:
            items.extend(fn())
        except Exception as e:  # one museum being down must not stop the others
            logging.warning(f'{fn.__name__} failed: {e}')
    if items:
        _save_json(POOL_PATH, {'built': time.time(), 'v': POOL_VERSION, 'items': items})
    elif cached.get('items'):
        return cached['items']
    return items


# --------------------------------------------------------------------------- judging a piece

COPY_WORDS = ['with frame', 'mit rahmen', 'framed', 'kopie', 'copy', 'copie', 'replica', 'detail', 'ausschnitt', 'reproduction',
              'style of', 'follower of', 'circle of', 'after ', 'nach ', 'workshop of', 'school of']


def same_key(title: str, artist: str) -> str:
    """Title + artist surname: the same painting even when file names differ."""
    a = re.sub(r'[^a-zà-ÿ ]+', ' ', (artist or '').lower()).split()
    return f"{norm_title(title)}|{a[-1] if a else ''}"


def norm_title(title: str, artist: str = '') -> str:
    """Key for spotting the same painting twice (copies, variant file names)."""
    t = re.sub(r'\([^)]*\)', ' ', (title or '').lower())
    t = re.sub(r'\b(kopie nach|copy after|after|nach|detail|ausschnitt)\b.*', '', t)
    t = re.sub(r'[^a-zà-ÿ0-9 ]+', ' ', t)
    t = ' '.join(w for w in t.split() if w not in ('the', 'a', 'an', 'de', 'der', 'die', 'het', 'le', 'la'))
    return t.strip()


def text_verdict(c: Dict) -> Optional[str]:
    """Return a reason to reject based on text, or None if the piece may be used."""
    who = f"{c.get('title', '')} | {c.get('artist', '')}".lower()
    if any(w in who for w in COPY_WORDS) or (c.get('artist') or '').lower().startswith(('after', 'style')):
        return 'copy or follower'
    if any(t in AIC_PEOPLE_SUBJECTS for t in c.get('tags') or []):
        return 'people (tags)'
    if _has_any(c.get('title', ''), PEOPLE_WORDS):
        return 'people (title)'
    if _has_any(c.get('text', ''), PEOPLE_DEPICTED + ['skating', 'skaters', 'people', 'men',
                                                       'sleigh', 'sleighs', 'sledges', 'hunting']):
        return 'people (description)'
    text = f"{c.get('title', '')} {c.get('text', '')} {' '.join(c.get('tags') or [])}"
    if not _has_any(text, LANDSCAPE_WORDS + ['landscapes', 'seascapes', 'seascape']):
        return 'not a landscape'
    if _has_any(c.get('title', ''), ANIMAL_SUBJECTS):
        return 'animal subject'
    r = c.get('ratio')
    if r is not None and not (MIN_RATIO <= r <= MAX_RATIO):
        return f'shape {r}'
    return None


def image_stats(img: Image.Image) -> Dict:
    img = img.convert('RGB')
    img.thumbnail((256, 256))
    gray = img.convert('L')
    st = ImageStat.Stat(gray)
    lum = st.mean[0] / 255.0
    contrast = st.stddev[0] / 255.0
    hsv = img.convert('HSV')
    px = list(hsv.getdata())
    rgb = list(img.getdata())
    n = len(px) or 1
    w, h = img.size
    lower = px[(h // 2) * w:]
    nl = len(lower) or 1
    snow = sum(1 for (hh, s, v) in lower if v > 190 and s < 40) / nl
    warm = sum(1 for (hh, s, v) in px if 8 <= hh <= 38 and s > 90 and v > 70) / n
    green = sum(1 for (hh, s, v) in px if 45 <= hh <= 110 and s > 60 and v > 60) / n
    sat = sum(s for (_, s, _) in px) / (255.0 * n)
    return {'lum': round(lum, 3), 'contrast': round(contrast, 3), 'snow': round(snow, 3),
            'warm': round(warm, 3), 'green': round(green, 3), 'sat': round(sat, 3),
            'ratio': round(w / h, 3) if h else None}


# In descriptions, season names are often dates ("in the winter of 1870"), so only words
# that describe what is painted count there.
DESC_SEASON_WORDS = {
    'winter': ['snow', 'snowy', 'snow-covered', 'snowfall', 'frozen', 'icy', 'hoarfrost', 'wintry'],
    'spring': ['blossoms', 'blossoming', 'orchard in bloom', 'springtime'],
    'summer': ['haystacks', 'wheatfield', 'summer day', 'midsummer'],
    'autumn': ['autumnal', 'autumn foliage', 'autumn leaves', 'falling leaves', 'fall foliage'],
}


def guess_season(c: Dict, stats: Dict) -> str:
    """Season from the title and museum tags, then from depicted-season words in the
    description. Colours are not used: pale skies look like snow and old varnish
    looks like autumn leaves."""
    title_tags = f"{c.get('title', '')} {' '.join(c.get('tags') or [])}"
    for s in ('winter', 'autumn', 'spring', 'summer'):
        if _has_any(title_tags, SEASON_WORDS[s]):
            return s
    desc = (c.get('text') or '')[:600]
    for s in ('winter', 'autumn', 'spring', 'summer'):
        if _has_any(desc, DESC_SEASON_WORDS[s]):
            return s
    return 'any'


def mood_score(c: Dict, stats: Dict) -> float:
    """Higher = darker and more dramatic."""
    text = f"{c.get('title', '')} {' '.join(c.get('tags') or [])}"
    score = (1.0 - stats['lum']) * 1.0 + stats['contrast'] * 1.2 - stats['sat'] * 0.3
    if _has_any(text, MOODY_WORDS):
        score += 0.25
    return round(score, 3)


def is_moody(c: Dict, stats: Dict, season: str) -> bool:
    limit = 0.60 if season == 'winter' else 0.47
    text = f"{c.get('title', '')} {' '.join(c.get('tags') or [])}"
    if _has_any(text, MOODY_WORDS):
        limit += 0.07
    return stats['lum'] <= limit


def judge(c: Dict) -> Optional[Dict]:
    """Full check of one candidate. Returns an accepted record, or None.

    Verdicts are cached so each piece is only measured once.
    """
    verdicts = _load_json(VERDICT_PATH, {})
    if verdicts.get(c['key'], {}).get('v') == VERDICT_VERSION:
        v = verdicts[c['key']]
        return v if v.get('ok') else None

    def reject(reason):
        verdicts[c['key']] = {'ok': False, 'why': reason, 'v': VERDICT_VERSION}
        _save_json(VERDICT_PATH, verdicts)
        return None

    if c.get('lazy'):
        resolved = _resolve_met(c)
        if resolved and resolved.get('error'):
            return None  # The Met didn't answer; try again another time
        if not resolved:
            return reject('not a public-domain painting')
        c = resolved
    why = text_verdict(c)
    if why:
        return reject(why)
    try:
        if c['key'].startswith('wc:'):
            time.sleep(0.5)
            r = requests.get(c['thumb'], headers=COMMONS_UA, timeout=30)
        else:
            r = _get(c['thumb'])
        r.raise_for_status()
        img = Image.open(BytesIO(r.content))
        stats = image_stats(img)
    except Exception as e:
        logging.info(f"Could not measure {c['key']}: {e}")
        return None  # transient; don't cache
    if stats['ratio'] and not (MIN_RATIO <= stats['ratio'] <= MAX_RATIO):
        return reject(f"shape {stats['ratio']}")
    season = guess_season(c, stats)
    rec = {k: c.get(k) for k in ('key', 'source', 'title', 'artist', 'date', 'images', 'page', 'tags')}
    rec.update({'ok': True, 'v': VERDICT_VERSION, 'season': season, 'stats': stats, 'mood': mood_score(c, stats),
                'moody': is_moody(c, stats, season)})
    verdicts[c['key']] = rec
    _save_json(VERDICT_PATH, verdicts)
    return rec


def find(season: str, moody: bool, keywords: List[str], exclude: set, want: int = 1,
         max_checks: int = 40, allow_any_season: bool = True) -> List[Dict]:
    """Find up to `want` accepted pieces for a season, skipping keys in `exclude`."""
    pool = [c for c in load_pool() if c['key'] not in exclude]
    random.shuffle(pool)
    verdicts = _load_json(VERDICT_PATH, {})
    # Already-judged good pieces first (fast), then unjudged ones.
    def current(k):
        return verdicts.get(k, {}).get('v') == VERDICT_VERSION
    known = [verdicts[c['key']] for c in pool if current(c['key']) and verdicts[c['key']].get('ok')]
    unknown = [c for c in pool if not current(c['key'])]
    def blob(x):
        return f"{x.get('title', '')} {x.get('text', '')} {' '.join(x.get('tags') or [])} {x.get('hint', '')}"

    def rank(x):
        b = blob(x)
        r = 0
        if season not in (None, 'any') and _has_any(b, SEASON_WORDS[season] + DESC_SEASON_WORDS[season]):
            r -= 2
        if keywords and _has_any(b, keywords):
            r -= 1
        if moody and _has_any(b, MOODY_WORDS):
            r -= 1
        return r

    known.sort(key=rank)
    unknown.sort(key=rank)
    unknown.reverse()  # pop() takes from the end, so the best go last

    exact, fallback = [], []

    def consider(rec):
        if not rec or (moody and not rec.get('moody')):
            return
        if season in (None, 'any') or rec['season'] == season:
            exact.append(rec)
        elif allow_any_season and rec['season'] == 'any':
            fallback.append(rec)

    for rec in known:
        consider(rec)
        if len(exact) >= want:
            break
    checks = 0
    while len(exact) < want and unknown and checks < max_checks:
        consider(judge(unknown.pop()))
        checks += 1
    exact.sort(key=lambda r: -r['mood'] if moody else 0)
    result = exact[:want]
    if len(result) < want:
        result += fallback[:want - len(result)]
    return result


def find_by_title(title: str) -> Optional[Dict]:
    """Look a painting up by title at each museum and judge it without the
    people/animal rules (for pieces you asked to keep)."""
    want = title.lower()
    cands: List[Dict] = []
    try:
        r = requests.post('https://api.artic.edu/api/v1/artworks/search', headers=UA, timeout=30, json={
            'q': title, 'query': {'term': {'is_public_domain': True}}, 'limit': 10,
            'fields': ['id', 'title', 'artist_title', 'date_display', 'image_id', 'thumbnail']})
        for a in (r.json().get('data') or []):
            if a.get('image_id') and want in (a.get('title') or '').lower():
                iid = a['image_id']
                cands.append({'key': f"aic:{a['id']}", 'source': 'Art Institute of Chicago',
                              'title': a['title'], 'artist': a.get('artist_title') or '',
                              'date': a.get('date_display') or '', 'tags': [], 'text': '',
                              'thumb': f'https://www.artic.edu/iiif/2/{iid}/full/400,/0/default.jpg',
                              'images': [f'https://www.artic.edu/iiif/2/{iid}/full/{s},/0/default.jpg'
                                         for s in (3000, 1686, 843)],
                              'page': f"https://www.artic.edu/artworks/{a['id']}"})
    except (requests.RequestException, ValueError):
        pass
    try:
        r = _get('https://openaccess-api.clevelandart.org/api/artworks/',
                 params={'q': title, 'cc0': 1, 'has_image': 1, 'limit': 10})
        for a in (r.json().get('data') or []):
            pr = (a.get('images') or {}).get('print') or {}
            if pr.get('url') and want in (a.get('title') or '').lower():
                cr = a.get('creators') or []
                cands.append({'key': f"cma:{a['id']}", 'source': 'Cleveland Museum of Art',
                              'title': a['title'], 'artist': re.sub(r'\s*\(.*$', '', (cr[0].get('description') if cr else '') or ''),
                              'date': a.get('creation_date') or '', 'tags': [], 'text': '',
                              'thumb': ((a.get('images') or {}).get('web') or {}).get('url') or pr['url'],
                              'images': [pr['url']], 'page': a.get('url') or ''})
    except (requests.RequestException, ValueError):
        pass
    try:
        r = _get('https://collectionapi.metmuseum.org/public/collection/v1.1/search',
                 params={'hasImages': 'true', 'q': title, 'limit': 10, 'offset': 0})
        for oid in (r.json().get('objectIDs') or [])[:10]:
            m = _resolve_met({'key': f'met:{oid}'})
            if m and not m.get('error') and want in (m.get('title') or '').lower():
                cands.append(m)
    except (requests.RequestException, ValueError):
        pass
    for c in cands:
        try:
            img = Image.open(BytesIO(_get(c['thumb']).content))
            stats = image_stats(img)
        except Exception:
            continue
        season = guess_season(c, stats)
        rec = dict(c)
        rec.update({'ok': True, 'season': season, 'stats': stats, 'mood': mood_score(c, stats),
                    'moody': is_moody(c, stats, season)})
        return rec
    return None


def download_full(rec: Dict) -> Optional[BytesIO]:
    images = list(rec.get('images') or [])
    if rec.get('key', '').startswith('wc:'):
        # Rebuild the URL list for records judged before thumbnail sizes were used.
        thumb = rec.get('thumb') or ''
        if '/thumb/' in thumb and not any('/thumb/' in u for u in images):
            images = [re.sub(r'/((?:lossy-)?(?:page\d+-)?)\d+px-', lambda m: f'/{m.group(1)}{z}px-', thumb)
                      for z in (3840, 2560, 1920)]
    for url in images:
        is_wc = 'wikimedia.org' in url
        for attempt in range(3):
            if is_wc:
                time.sleep(1.5 + attempt * 10)
            try:
                r = requests.get(url, timeout=120, headers=COMMONS_UA if is_wc else UA)
                if r.status_code == 429:
                    continue
                if r.status_code in (400, 404, 500):
                    break      # e.g. thumbnail size larger than the original
                r.raise_for_status()
                if 'image' not in r.headers.get('content-type', 'image'):
                    break
                return BytesIO(r.content)
            except requests.RequestException as e:
                logging.info(f'Download failed for {url[:120]}: {e}')
                break
    return None


def _download_full_old(rec: Dict) -> Optional[BytesIO]:
    for url in rec.get('images') or []:
        try:
            r = _get(url, timeout=120)
            r.raise_for_status()
            if 'image' not in r.headers.get('content-type', 'image'):
                continue
            return BytesIO(r.content)
        except requests.RequestException as e:
            logging.info(f'Download failed for {url}: {e}')
    return None


# --------------------------------------------------------------------------- source interface

last_meta: Dict = {}
_picked: Dict[str, Dict] = {}


def get_image_url(args):
    global last_meta
    theme_season, keywords = parse_theme(getattr(args, 'theme', '') or '')
    season = (getattr(args, 'season', '') or '').lower() or theme_season or current_season()
    if season == 'auto':
        season = theme_season or current_season()
    moody = bool(getattr(args, 'moody', False))
    logging.info(f'Museum landscapes: season={season}, moody={moody}, keywords={keywords or "-"}')
    pool_keys = {c['key'] for c in load_pool()}
    shown = pool_keys - set(history.unseen(pool_keys))
    picks = find(season, moody, keywords, exclude=shown)
    if not picks and moody:
        logging.info('No unseen moody piece found for this season, relaxing the mood filter')
        picks = find(season, False, keywords, exclude=shown)
    if not picks:
        logging.info('Every matching piece has been shown; starting the rotation again')
        history.forget(shown)
        picks = find(season, moody, keywords, exclude=set())
    if not picks:
        logging.error('No museum landscape could be found')
        return None
    rec = picks[0]
    _picked[rec['key']] = rec
    last_meta = {k: rec.get(k) for k in ('key', 'source', 'title', 'artist', 'date', 'season', 'page')}
    last_meta['mood'] = rec.get('mood')
    logging.info(f"Picked \"{rec['title']}\" by {rec['artist']} ({rec['source']}, season {rec['season']}, "
                 f"brightness {rec['stats']['lum']})")
    return rec['key']


def get_image(args, image_url) -> Tuple[Optional[BytesIO], Optional[str]]:
    rec = _picked.get(image_url) or _load_json(VERDICT_PATH, {}).get(image_url)
    if not rec:
        return None, None
    data = download_full(rec)
    if data is None:
        logging.error(f"Could not download \"{rec['title']}\"")
        return None, None
    history.mark(rec['key'])
    return data, 'JPEG'
