FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY blackboard ./blackboard

RUN pip install --no-cache-dir . \
    && useradd --create-home --shell /usr/sbin/nologin blackboard \
    && mkdir -p /data \
    && chown blackboard:blackboard /data

USER blackboard

VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=3).read()"

CMD ["agent-blackboard", "ui", "--host", "0.0.0.0", "--port", "8787", "--db", "/data/blackboard.db"]
