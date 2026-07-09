FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    CATCH_MAGIC=True \
    U2_INTERVAL=120 \
    U2_RSS_HTTP_BIND=0.0.0.0 \
    U2_RSS_HTTP_PORT=8787 \
    U2_RSS_MAX_ITEMS=20 \
    U2_MAX_SEEDER_NUM=5 \
    U2_DOWNLOAD_NON_FREE=false \
    U2_MIN_DAY=7 \
    U2_DOWNLOAD_OLD=true \
    U2_DOWNLOAD_NEW=false \
    U2_MAGIC_SELF=false \
    U2_EFFECTIVE_DELAY=60 \
    U2_DOWNLOAD_DEAD_TO=false \
    U2_CHECK_PEERLIST=false \
    U2_DA_QIAO=true \
    U2_MIN_RE_DL_DAYS=0 \
    U2_SIZE_FILTER=0,-1 \
    U2_DATA_DIR=/data

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY catch_magic.py /app/catch_magic.py

VOLUME ["/data"]
EXPOSE 8787

CMD ["python", "-u", "/app/catch_magic.py"]
