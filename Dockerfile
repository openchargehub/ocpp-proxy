# Multi-stage build supporting both standalone and Home Assistant add-on
ARG BUILD_FROM=ghcr.io/hassio-addons/base-python:14.0.1
FROM ${BUILD_FROM}

# Set shell for add-on compatibility
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Pinned deliberately. The original unpinned install tracked Poetry 2.x, which
# depends on backports.zstd; that package has no Alpine wheel, so the install
# tried to compile it and failed in CI. 1.8.5 resolves entirely from wheels and
# is what the --only flags below are written against.
RUN pip3 install --break-system-packages "poetry==1.8.5"

# Copy dependency files
WORKDIR /app
COPY pyproject.toml poetry.lock* ./

# Install Python dependencies.
# No build toolchain is installed on purpose: the runtime deps all ship
# musllinux wheels, and adding musl-dev here conflicts with the frozen
# musl pin in the base image (musl-dev-1.2.5-r4 vs musl=1.2.5-r0).
RUN poetry config virtualenvs.create false \
    && poetry install --only main --no-root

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
    maintainer="OpenChargeHub" \
    org.opencontainers.image.title="OCPP Proxy" \
    org.opencontainers.image.description="Multi-version OCPP proxy for secure EV charger sharing" \
    org.opencontainers.image.vendor="OpenChargeHub" \
    org.opencontainers.image.authors="OpenChargeHub" \
    org.opencontainers.image.licenses="MIT" \
    org.opencontainers.image.url="https://github.com/openchargehub/ocpp-proxy" \
    org.opencontainers.image.source="https://github.com/openchargehub/ocpp-proxy" \
    org.opencontainers.image.documentation="https://github.com/openchargehub/ocpp-proxy" \
    org.opencontainers.image.created="${BUILD_DATE}" \
    org.opencontainers.image.revision="${BUILD_REF}" \
    org.opencontainers.image.version="${BUILD_VERSION}"

# Default command (can be overridden by run script)
CMD ["/run.sh"]
