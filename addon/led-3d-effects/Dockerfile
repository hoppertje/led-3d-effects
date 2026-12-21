# Built by Home Assistant itself, with this folder as build context.
# The base image is fixed on purpose: Supervisor may pass its own BUILD_FROM
# argument, which would replace this image by one without Python.
FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1

COPY requirements.txt /tmp/requirements.txt
# Wheels only: compiling numpy on a Raspberry Pi would take very long.
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY app /opt/led-3d-effects
COPY rootfs /
RUN chmod a+x /etc/s6-overlay/s6-rc.d/led-3d-effects/run \
        /etc/s6-overlay/s6-rc.d/led-3d-effects/finish

ENV PYTHONPATH=/opt/led-3d-effects \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

LABEL \
    io.hass.type="app" \
    org.opencontainers.image.title="LED 3D Effects" \
    org.opencontainers.image.source="https://github.com/hoppertje/led-3d-effects"
