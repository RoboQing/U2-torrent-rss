FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RSS_INTERVAL_SECONDS=600 \
    CATCH_MAGIC=True \
    QB_URL=http://host.docker.internal:8080 \
    QB_USER=admin \
    SAVE_PATH=/downloads \
    BUFFER=5G \
    STATE_FILE=/state/seen.json \
    MAX_ITEMS=10 \
    PEER_FILTER_ENABLED=true \
    MAX_SEEDER_NUM=4 \
    MIN_LEECH_SEED_RATIO=2.0 \
    TORRENT_CATEGORY=rss \
    TORRENT_TAGS=rss-auto \
    CLEAN_CATEGORY=rss \
    MIN_RATIO=0.0 \
    KEEP_DAYS=0 \
    DELETE_WAIT=30 \
    TIMEOUT=30 \
    DRY_RUN=false \
    FIRST_RUN_SKIP_EXISTING=true

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY qbit_rss_space_manager.py /app/qbit_rss_space_manager.py
COPY entrypoint.sh /entrypoint.sh

RUN chmod +x /entrypoint.sh \
    && mkdir -p /downloads /state

VOLUME ["/downloads", "/state"]

ENTRYPOINT ["/entrypoint.sh"]
