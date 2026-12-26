# Multi-arch image (linux/amd64, linux/arm64, linux/arm/v7) for Raspberry Pi, NAS, and homelab servers.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    XDG_CONFIG_HOME=/data

RUN apt-get update -qq \
    && apt-get install -y --no-install-recommends ffmpeg openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --prefer-binary -r /app/requirements.txt

COPY caster.py hls_manager.py device_backends.py state_store.py roku_caster.py /app/
COPY static/ /app/static/
COPY extension-firefox/ /app/extension-firefox/
COPY vlc-extension/ /app/vlc-extension/

RUN useradd --create-home --uid 1000 caster \
    && mkdir -p /data /media \
    && chown -R caster:caster /app /data /media

USER caster

EXPOSE 8088 8443

ENTRYPOINT ["python3", "-u", "/app/caster.py"]
CMD ["--host", "0.0.0.0", "--port", "8088", "--allow-lan-ui", "--https", "--https-port", "8443"]
