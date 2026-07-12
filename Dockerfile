FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends iproute2 curl usbutils network-manager tini \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY scripts/entrypoint.sh /app/scripts/entrypoint.sh
RUN chmod 0755 /app/scripts/entrypoint.sh && mkdir -p /app/data /app/logs

EXPOSE 18083
ENTRYPOINT ["/usr/bin/tini", "--", "/app/scripts/entrypoint.sh"]
