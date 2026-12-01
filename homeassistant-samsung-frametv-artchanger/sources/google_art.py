import logging
import random
import requests
import subprocess
import os
import json
from io import BytesIO
from typing import Optional, Tuple, Union, List, Dict

SEARCH_URL = "https://artsandculture.google.com/api/search"


def _find_cobjects(node, found):
    """Walk the nested search response and collect artwork entries."""
    if isinstance(node, list):
        if node and node[0] == "stella.common.cobject":
            found.append(node)
        else:
            for child in node:
                _find_cobjects(child, found)
    return found


def _search(query: str) -> list:
    response = requests.get(SEARCH_URL, params={"q": query, "s": 100, "pt": "asset", "hl": "en"},
                            headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    response.raise_for_status()
    text = response.text
    if text.startswith(")]}'"):
        text = text[4:]
    artworks = []
    for obj in _find_cobjects(json.loads(text), []):
        link = obj[4] if len(obj) > 4 else None
        if not isinstance(link, str) or not link.startswith("/asset/"):
            continue
        try:
            ratio = float(obj[10][1])
        except (IndexError, TypeError, ValueError):
            ratio = None
        artworks.append((link, ratio, obj[1] or "", obj[2] or "unknown artist"))
    return artworks


def search_theme(theme: str) -> Optional[str]:
    """Search Google Arts & Culture for paintings matching a theme and return a random wide one."""
    logging.info(f'Searching Google Arts & Culture for theme: "{theme}"')
    try:
        # Asking for paintings keeps out museum objects (e.g. a "Winter Cap" hat).
        artworks = _search(f"{theme} painting")
        if not artworks:
            artworks = _search(theme)
    except (requests.RequestException, ValueError) as e:
        logging.error(f"Theme search failed: {str(e)}")
        return None

    if not artworks:
        logging.warning(f'No artworks found for theme "{theme}"')
        return None

    # The Frame is 16:9, so prefer wide pieces that crop well.
    wide = [a for a in artworks if a[1] and a[1] >= 1.2] or artworks
    # Prefer pieces whose title names the theme ("Hunters in the Snow (Winter)"),
    # since "painting" searches also return loosely related works.
    words = [w for w in theme.lower().replace("-", " ").split() if len(w) >= 3]
    on_theme = [a for a in wide if any(w in a[2].lower() for w in words)]
    pool = on_theme if len(on_theme) >= 3 else wide
    link, ratio, title, creator = random.choice(pool)
    logging.info(f'Theme "{theme}": picked "{title}" by {creator} '
                 f'({len(on_theme)} titled on-theme, {len(wide)} wide, {len(artworks)} results)')
    return f"https://artsandculture.google.com{link}"


def get_image_url(args):
    theme = (getattr(args, "theme", None) or "").strip()
    if theme and theme.lower() not in ("random", "none", "unknown", "unavailable"):
        # Several themes can be given, e.g. "winter, christmas, snow" - one is picked each time.
        options = [t.strip() for t in theme.split(",") if t.strip()]
        url = search_theme(random.choice(options))
        if url:
            return url
        logging.info('Falling back to a random Google Art image')
    logging.info('Fetching image list from Google Arts & Culture...')
    json_url = "https://www.gstatic.com/culturalinstitute/tabext/imax_2_2.json"
    try:
        response = requests.get(json_url)
        response.raise_for_status()
        image_list: list[dict[str, Union[str, dict]]] = response.json()
        if not image_list:
            raise ValueError("Empty image list received")

        selected_image: dict[str, Union[str, dict]] = random.choice(image_list)
        return f"https://artsandculture.google.com/{selected_image['link']}"
    except (requests.RequestException, ValueError, KeyError) as e:
        logging.error(f"Error getting image url: {str(e)}")
        return None

def get_image(args, image_url) -> Tuple[Optional[BytesIO], Optional[str]]:
    download_high_res = args.download_high_res

    if download_high_res:
        logging.info(f'Downloading high-res image from {image_url}')
        output_file: str = "temp.jpg"

        try:
            subprocess.run(["dezoomify-rs", "--max-width", "5001", "--compression", "0", image_url, output_file], check=True)
            with open(output_file, 'rb') as f:
                image_data: BytesIO = BytesIO(f.read())
            os.remove(output_file)  # Clean up the temporary file
            return image_data, 'JPEG'
        except subprocess.CalledProcessError as e:
            logging.error(f"Failed to download high-res image: {str(e)}")
            return None, None
        except OSError as e:
            logging.error(f"Failed to remove temporary file: {str(e)}")
            # Continue execution even if file removal fails
    else:
        try:
            image_url = image_url + "=w3840-h2160-c"
            logging.info(f'Downloading image from {image_url}')
            image_response = requests.get(image_url)
            image_response.raise_for_status()
            image_data = BytesIO(image_response.content)
        
            return image_data, 'JPEG'
        except (requests.RequestException, ValueError, KeyError) as e:
            logging.error(f"Error getting image: {str(e)}")
            return None, None