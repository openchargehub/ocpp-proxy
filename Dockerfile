# Multi-stage build supporting both standalone and Home Assistant add-on
ARG BUILD_FROM=ghcr.io/hassio-addons/base-python:14.0.1
FROM ${BUILD_FROM}

# Set shell for add-on compatibility
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Poetry is pinned to the 2.x line that wrote poetry.lock (lock version 2.1);
# 1.8.x only warns that it may misread that file.
RUN pip3 install --break-system-packages "poetry>=2.0,<3.0"

# Copy dependency files
WORKDIR /app
COPY pyproject.toml poetry.lock ./

# Install Python dependencies.
# Poetry 2.x needs a C compiler to build backports.zstd (no Alpine wheel), and
# `--upgrade musl` is required or musl-dev conflicts with the frozen musl pin in
# the base image. The toolchain is removed afterwards to keep the image slim.
RUN apk add --no-cache --upgrade musl musl-dev gcc python3-dev \
    && poetry config virtualenvs.create false \
    && poetry install --only main --no-root \
    && apk del musl-dev gcc python3-dev \
    && rm -rf /var/cache/apk/*

# Copy application source
COPY src/ /app/src/

# Home Assistant runs the add-on through this script; standalone use gets the
# same entrypoint so both paths behave identically.
COPY addons/ocpp-proxy/run.sh /run.sh
RUN chmod a+x /run.sh

# Expose WebSocket port
EXPOSE 9000

# Labels for Home Assistant add-on
LABEL \
    io.hass.name="OCPP Proxy" \
    io.hass.description="Multi-version OCPP proxy for secure EV charger sharing" \
    io.hass.arch="${BUILD_ARCH}" \
    io.hass.type="addon" \
    io.hass.version="${BUILD_VERSION}" \
    maintainer="Matthew Gall <me@matthewgall.dev>" \
    org.opencontainers.image.title="OCPP Proxy" \
    org.opencontainers.image.description="Multi-version OCPP proxy for secure EV charger sharing" \
    org.opencontainers.image.vendor="Matthew Gall" \
    org.opencontainers.image.authors="Matthew Gall <me@matthewgall.dev>" \
    org.opencontainers.image.licenses="MIT" \
    org.opencontainers.image.url="https://github.com/openchargehub/ocpp-proxy" \
    org.opencontainers.image.source="https://github.com/openchargehub/ocpp-proxy" \
    org.opencontainers.image.documentation="https://github.com/openchargehub/ocpp-proxy" \
    org.opencontainers.image.created="${BUILD_DATE}" \
    org.opencontainers.image.revision="${BUILD_REF}" \
    org.opencontainers.image.version="${BUILD_VERSION}"

# Default command (can be overridden by run script)
CMD ["/run.sh"]
