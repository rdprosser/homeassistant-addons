import os
import logging
import random
from io import BytesIO
from typing import List, Tuple, Optional

from utils import history

# /media/frame is Home Assistant's media folder; the landscape library has its own source.
folder_path = '/media/frame' if os.path.isdir('/media') else 'frame'
SKIP_DIRS = {'library'}

last_meta = {}


def get_media_folder_images() -> List[str]:
    """All JPG/PNG files under the folder (subfolders included, the library excluded)."""
    out = []
    for root, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith('.')]
        for f in files:
            if f.lower().endswith(('.jpg', '.jpeg', '.png')):
                out.append(os.path.relpath(os.path.join(root, f), folder_path))
    return out


def get_image_url(args):
    global last_meta
    files = get_media_folder_images()
    if not files:
        logging.info('No images found in the media folder.')
        return None
    keys = [f'media:{f}' for f in files]
    fresh = history.unseen(keys) or keys
    if fresh is keys:
        history.forget(keys)
    pick = random.choice(fresh)[6:]
    name = os.path.splitext(os.path.basename(pick))[0]
    parts = name.split('--')
    last_meta = {'key': f'media:{pick}', 'source': 'Media folder', 'title': parts[0].replace('-', ' '),
                 'artist': parts[1].replace('-', ' ') if len(parts) > 1 else '', 'date': '',
                 'season': '', 'page': ''}
    return pick


def get_image(args, image_url) -> Tuple[Optional[BytesIO], Optional[str]]:
    full_path = os.path.join(folder_path, image_url)
    if not os.path.exists(full_path):
        logging.error(f"File not found: {full_path}")
        return None, None
    file_type = 'PNG' if full_path.lower().endswith('.png') else 'JPEG'
    with open(full_path, 'rb') as f:
        data = BytesIO(f.read())
    history.mark(f'media:{image_url}')
    return data, file_type
