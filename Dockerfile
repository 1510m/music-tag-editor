FROM python:3.12-slim

LABEL org.opencontainers.image.title="Music Tag Editor" \
      org.opencontainers.image.description="Self-hosted Docker music tag editor with multi-source metadata scraping" \
      org.opencontainers.image.version="1.2.7"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# gosu 用于以指定 PUID/PGID 运行；创建可被改 UID/GID 的默认用户 abc
RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 1000 abc \
    && useradd -o -u 1000 -g 1000 -m -s /bin/sh abc

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

# /music 默认音乐库挂载点；/config 用于持久化设置
RUN mkdir -p /music /config && chown -R abc:abc /config

COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
