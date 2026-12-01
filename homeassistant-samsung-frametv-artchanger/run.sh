#!/usr/bin/with-contenv bashio

TVIP=$(bashio::config 'tv')

mkdir -p /media/frame
echo "Using ${TVIP} as the IP's of the Samsung Frame"

PARAMS=""

if bashio::config.true 'google_art'; then
    PARAMS="${PARAMS} --google-art"
fi
if bashio::config.true 'bing_wallpapers'; then
    PARAMS="${PARAMS} --bing-wallpapers"
fi
if bashio::config.true 'media_folder'; then
    PARAMS="${PARAMS} --media-folder"
fi
if bashio::config.true 'download_high_res'; then
    PARAMS="${PARAMS} --download-high-res"
fi
if bashio::config.true 'same_image'; then
    PARAMS="${PARAMS} --same-image"
fi

# Theme: the add-on option wins; otherwise read the Home Assistant helper input_text.frame_art_theme
THEME=$(bashio::config 'theme')
if [ -z "${THEME}" ] || [ "${THEME}" = "null" ]; then
    THEME=$(curl -s -m 10 -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
        http://supervisor/core/api/states/input_text.frame_art_theme | jq -r '.state // empty' 2>/dev/null)
fi
case "${THEME}" in unknown|unavailable|null) THEME="" ;; esac
if [ -n "${THEME}" ]; then
    echo "Art theme: ${THEME}"
else
    echo "No art theme set, picking at random"
fi

python3 art.py --tvip ${TVIP} ${PARAMS} --theme "${THEME}"

echo "done, closing now!"
kill -s SIGHUP 1
