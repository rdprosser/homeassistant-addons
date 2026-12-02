#!/usr/bin/with-contenv bashio

TVIP=$(bashio::config 'tv')

mkdir -p /media/frame
echo "Using ${TVIP} as the IP's of the Samsung Frame"

PARAMS=""

ha_state() {
    curl -s -m 10 -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
        "http://supervisor/core/api/states/$1" | jq -r '.state // empty' 2>/dev/null
}

if bashio::config.true 'museum'; then
    PARAMS="${PARAMS} --museum"
fi
if bashio::config.true 'library'; then
    PARAMS="${PARAMS} --library"
fi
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
    THEME=$(ha_state input_text.frame_art_theme)
fi

# Season: add-on option, else helper input_select.frame_art_season, else by today's date
SEASON=$(bashio::config 'season')
if [ -z "${SEASON}" ] || [ "${SEASON}" = "null" ]; then
    SEASON=$(ha_state input_select.frame_art_season)
fi
SEASON=$(echo "${SEASON}" | tr '[:upper:]' '[:lower:]')
case "${SEASON}" in winter|spring|summer|autumn|any) ;; fall) SEASON="autumn" ;; *) SEASON="auto" ;; esac
echo "Season: ${SEASON}"
PARAMS="${PARAMS} --season ${SEASON}"

# Moody: helper input_boolean.frame_art_moody overrides the add-on option when it exists
MOODY=$(ha_state input_boolean.frame_art_moody)
if [ "${MOODY}" = "on" ] || { [ "${MOODY}" != "off" ] && bashio::config.true 'moody'; }; then
    PARAMS="${PARAMS} --moody"
    echo "Preferring moody, dramatic paintings"
fi

# Library build: requested by the dashboard through input_boolean.frame_art_build_library
if [ "$(ha_state input_boolean.frame_art_build_library)" = "on" ]; then
    SIZE=$(bashio::config 'library_size')
    case "${SIZE}" in ''|null|*[!0-9]*) SIZE=300 ;; esac
    PARAMS="${PARAMS} --build-library ${SIZE}"
    echo "Building the landscape library (up to ${SIZE} paintings)"
fi
case "${THEME}" in unknown|unavailable|null) THEME="" ;; esac
if [ -n "${THEME}" ]; then
    echo "Art theme: ${THEME}"
else
    echo "No art theme set, picking at random"
fi

# Art Mode colour tone from helper input_number.frame_art_color_tone (-5..5)
TONE=$(ha_state input_number.frame_art_color_tone)
case "${TONE}" in ''|unknown|unavailable|null) ;; *) PARAMS="${PARAMS} --color-tone ${TONE%.*}" ;; esac
if [ "$(ha_state input_boolean.frame_art_previous)" = "on" ]; then
    PARAMS="${PARAMS} --previous"
    echo "Going back to the previous artwork"
fi
if [ "$(ha_state input_boolean.frame_art_settings_only)" = "on" ]; then
    PARAMS="${PARAMS} --settings-only"
    echo "Applying TV settings only"
fi

KEEP=$(bashio::config 'keep_titles')
case "${KEEP}" in null) KEEP="" ;; esac

python3 art.py --tvip ${TVIP} ${PARAMS} --theme "${THEME}" --keep-titles "${KEEP}"

echo "done, closing now!"
kill -s SIGHUP 1
