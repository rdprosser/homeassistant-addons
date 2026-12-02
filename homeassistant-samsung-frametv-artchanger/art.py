import sys
import logging
import os
import json
import argparse
from io import BytesIO
import random

sys.path.append('../')

from samsungtvws import SamsungTVWS
from sources import bing_wallpapers, google_art, media_folder, museum, library
from utils.utils import Utils

# Add command line argument parsing
parser = argparse.ArgumentParser(description='Upload images to Samsung TV.')
parser.add_argument('--upload-all', action='store_true', help='Upload all images at once')
parser.add_argument('--debug', action='store_true', help='Enable debug mode to check if TV is reachable')
parser.add_argument('--tvip', help='Comma-separated IP addresses of Samsung Frame TVs')
parser.add_argument('--same-image', action='store_true', help='Use the same image for all TVs (default: different images)')
parser.add_argument('--google-art', action='store_true', help='Download and upload image from Google Arts & Culture')
parser.add_argument('--download-high-res', action='store_true', help='Download high resolution image using dezoomify-rs')
parser.add_argument('--bing-wallpapers', action='store_true', help='Download and upload image from Bing Wallpapers')
parser.add_argument('--media-folder', action='store_true', help='Use images from the local media folder')
parser.add_argument('--theme', default='', help='Theme keywords, comma-separated (a season word picks that season)')
parser.add_argument('--museum', action='store_true', help='Landscape paintings from museum open-access collections')
parser.add_argument('--library', action='store_true', help='Use the season-tagged landscape library in /media/frame/library')
parser.add_argument('--season', default='auto', help='auto, winter, spring, summer, autumn or any')
parser.add_argument('--moody', action='store_true', help='Prefer dark, dramatic paintings')
parser.add_argument('--build-library', type=int, default=0, help='Fill the library up to N paintings in total first')
parser.add_argument('--color-tone', type=int, default=None, help='Set the Art Mode colour tone (-5..5) first')
parser.add_argument('--previous', action='store_true', help='Put the previously shown upload back on the TV')
parser.add_argument('--settings-only', action='store_true', help='Only apply TV settings, do not change the art')
parser.add_argument('--keep-titles', default='', help='Semicolon-separated painting titles to always include in the library')
parser.add_argument('--debugimage', action='store_true', help='Save downloaded and resized images for inspection')

args = parser.parse_args()

# Set the path to the file that will store the list of uploaded filenames
upload_list_path = '/data/uploaded_files.json' if os.path.isdir('/data') else 'uploaded_files.json'

# Load the list of uploaded filenames from the file
if os.path.isfile(upload_list_path):
    with open(upload_list_path, 'r') as f:
        uploaded_files = json.load(f)
else:
    uploaded_files = []

# Increase debug level
logging.basicConfig(level=logging.INFO)

def log_art_settings(tv) -> None:
    """Write the TV's Art Mode picture settings to the log (brightness, colour tone, sensor)."""
    try:
        settings = tv.art().get_artmode_settings()
        if isinstance(settings, list):
            summary = {s.get('item'): s.get('value') for s in settings if isinstance(s, dict)}
        else:
            summary = settings
        logging.info(f'TV Art Mode settings: {json.dumps(summary)}')
    except Exception as e:
        logging.info(f'Could not read Art Mode settings ({e}); trying single values')
        for name in ('get_brightness', 'get_color_temperature', 'get_brightness_sensor_setting'):
            try:
                logging.info(f'TV {name[4:]}: {getattr(tv.art(), name)()}')
            except Exception as e2:
                logging.info(f'TV {name[4:]}: unavailable ({e2})')


def apply_tv_settings() -> None:
    for ip in (args.tvip.split(',') if args.tvip else []):
        tv = SamsungTVWS(ip)
        if args.color_tone is not None:
            v = max(-5, min(5, args.color_tone))
            try:
                tv.art().set_color_temperature(v)
                logging.info(f'Set Art Mode colour tone to {v} on {ip}')
            except Exception as e:
                logging.error(f'Could not set colour tone on {ip}: {e}')
        log_art_settings(tv)


if args.settings_only:
    apply_tv_settings()
    sys.exit(0)

if args.previous:
    ids = [u.get('remote_filename') for u in uploaded_files if u.get('remote_filename')]
    if len(ids) < 2:
        logging.error('No previous artwork recorded')
        sys.exit(0)
    prev = ids[-2]
    for ip in (args.tvip.split(',') if args.tvip else []):
        try:
            SamsungTVWS(ip).art().select_image(prev, show=True)
            logging.info(f'Back to previous artwork {prev} on {ip}')
        except Exception as e:
            logging.error(f'Could not select previous artwork {prev}: {e}')
            sys.exit(0)
    # swap the last two, so pressing Previous again goes back to where you were
    i = max(i for i, u in enumerate(uploaded_files) if u.get('remote_filename') == prev)
    uploaded_files.append(uploaded_files.pop(i))
    with open(upload_list_path, 'w') as f:
        json.dump(uploaded_files, f)
    sys.exit(0)

if args.build_library > 0:
    logging.info(f'Building the landscape library: up to {args.build_library} paintings')
    library.build(total=args.build_library, moody=args.moody, keep_titles=args.keep_titles.split(';'))

sources = []
if args.museum:
    sources.append(museum)
if args.library:
    sources.append(library)
if args.bing_wallpapers:
    sources.append(bing_wallpapers)
if args.google_art:
    sources.append(google_art)
if args.media_folder:
    sources.append(media_folder)

if not sources:
    logging.error('No image source specified. Please use --museum, --library, --google-art, --bing-wallpapers, or --media-folder')
    sys.exit(1)

tvip = args.tvip.split(',') if args.tvip else []
use_same_image = args.same_image

utils = Utils(args.tvip, uploaded_files)

def process_tv(tv_ip: str, image_data: BytesIO, file_type: str, image_url: str, remote_filename: str, source_name: str):
    tv = SamsungTVWS(tv_ip)

    # Check if TV supports art mode
    if not tv.art().supported():
        logging.warning(f'TV at {tv_ip} does not support art mode.')
        return

    if remote_filename is None:
        try:
            logging.info(f'Uploading image to TV at {tv_ip}')
            remote_filename = tv.art().upload(image_data.getvalue(), file_type=file_type, matte="none")
            if remote_filename is None:
                raise Exception('No remote filename returned')

            tv.art().select_image(remote_filename, show=True)
            logging.info(f'Image uploaded and selected on TV at {tv_ip}')
            log_art_settings(tv)
            uploaded_files.append({
                'file': image_url,
                'remote_filename': remote_filename,
                'tv_ip': tv_ip if len(tvip) > 1 else None,
                'source': source_name
            })
            with open(upload_list_path, 'w') as f:
                json.dump(uploaded_files, f)
        except Exception as e:
            logging.error(f'There was an error uploading the image to TV at {tv_ip}: ' + str(e))
    else:
        if not args.upload_all:
            logging.info(f'Setting existing image on TV at {tv_ip}, skipping upload')
            tv.art().select_image(remote_filename, show=True)

def get_image_for_tv(tv_ip: str):
    order = random.sample(sources, len(sources))
    image_url = None
    for selected_source in order:
        logging.info(f'Selected source: {selected_source.__name__}')
        image_url = selected_source.get_image_url(args)
        if image_url:
            break
        logging.info(f'{selected_source.__name__} gave nothing, trying the next source')
    if not image_url:
        return None, None, None, None, None
    remote_filename = utils.get_remote_filename(image_url, selected_source.__name__, tv_ip)

    if remote_filename:
        return None, None, image_url, remote_filename, selected_source.__name__

    image_data, file_type = selected_source.get_image(args, image_url)
    if image_data is None:
        return None, None, None, None, None

    save_debug_image(image_data, f'debug_{selected_source.__name__}_original.jpg')

    logging.info('Resizing and cropping the image...')
    resized_image_data = utils.resize_and_crop_image(image_data)

    save_debug_image(resized_image_data, f'debug_{selected_source.__name__}_resized.jpg')
    meta = dict(getattr(selected_source, 'last_meta', None) or {})
    meta.setdefault('source', selected_source.__name__.split('.')[-1])
    meta.setdefault('key', image_url)
    export_for_home_assistant(resized_image_data, meta)

    return resized_image_data, file_type, image_url, None, selected_source.__name__

def save_debug_image(image_data: BytesIO, filename: str) -> None:
    if args.debugimage:
        with open(filename, 'wb') as f:
            f.write(image_data.getvalue())
        logging.info(f'Debug image saved as {filename}')

def export_for_home_assistant(image_data: BytesIO, meta: dict) -> None:
    try:
        export_dir = '/homeassistant/www'
        export_path = f'{export_dir}/frame-current.jpg'

        os.makedirs(export_dir, exist_ok=True)

        with open(export_path, 'wb') as f:
            f.write(image_data.getvalue())
        import re, time
        label = ' - '.join(x for x in (meta.get('title'), meta.get('artist')) if x) or time.strftime('frame-%Y%m%d-%H%M')
        meta['save_name'] = re.sub(r'[^\w\s.,()-]', '', label, flags=re.UNICODE).strip()[:120] + '.jpg'
        meta['shown_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        with open(f'{export_dir}/frame-current.json', 'w') as f:
            json.dump(meta, f, ensure_ascii=False)

        logging.info(f'Exported current art image to {export_path}: {label}')
    except Exception as e:
        logging.error(f'Failed to export current art image for Home Assistant: {e}')

if tvip:
    if len(tvip) > 1 and use_same_image:
        image_data, file_type, image_url, remote_filename, source_name = get_image_for_tv(None)
        for tv_ip in tvip:
            process_tv(tv_ip, image_data, file_type, image_url, remote_filename, source_name)
    else:
        for tv_ip in tvip:
            image_data, file_type, image_url, remote_filename, source_name = get_image_for_tv(tv_ip)
            process_tv(tv_ip, image_data, file_type, image_url, remote_filename, source_name)
else:
    logging.error('No TV IP addresses specified. Please use --tvip')
    sys.exit(1)
