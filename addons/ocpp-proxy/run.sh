#!/usr/bin/with-contenv bashio

bashio::log.info "Starting OCPP Proxy..."

# Home Assistant stores add-on options as JSON in /data/options.json.
# Config falls back to /data/options.yaml, which does not exist in the
# container, so it must be pointed at the real file or every option
# silently becomes its default.
export ADDON_CONFIG_FILE="/data/options.json"
export LOG_DB_PATH="/data/usage_log.db"
export PORT=9000

if [ -f "${ADDON_CONFIG_FILE}" ]; then
    if bashio::config.true 'allow_shared_charging'; then
        bashio::log.info "Shared charging is enabled"
    else
        bashio::log.info "Shared charging is disabled"
    fi

    if bashio::config.exists 'presence_sensor'; then
        bashio::log.info "Presence sensor: $(bashio::config 'presence_sensor')"
    fi

    if bashio::config.exists 'override_input_boolean'; then
        bashio::log.info "Override input: $(bashio::config 'override_input_boolean')"
    fi

    bashio::log.info "OCPP version: $(bashio::config 'ocpp_version')"
else
    # Plain `docker run` has no add-on options; the app falls back to defaults.
    bashio::log.info "No add-on options file, using defaults"
fi

bashio::log.info "Listening on port ${PORT}"

# The supervisor provides the HA API. Default the token, because run.sh executes
# under `set -u` via with-contenv and an unbound variable would abort the
# container on any non-HA Docker run.
if [ -n "${SUPERVISOR_TOKEN:-}" ]; then
    export HA_URL="http://supervisor/core"
    export HA_TOKEN="${SUPERVISOR_TOKEN}"
fi

# Dependencies are installed with --no-root, so the app itself is found via
# PYTHONPATH rather than as an installed distribution.
export PYTHONPATH="/app/src:${PYTHONPATH:-}"

exec python3 -m ocpp_proxy.main
