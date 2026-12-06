FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    WELD_DB_PATH=/app/var/welding_query.db \
    WELD_PORT=8000

WORKDIR /app

COPY src /app/src
COPY docs /app/docs
COPY tests /app/tests
COPY configs /app/configs
COPY sample_data /app/sample_data

RUN mkdir -p /app/var

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python3", "-c", "import urllib.request, sys; r = urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3); sys.exit(0 if r.status == 200 else 1)"]

CMD ["python3", "-m", "welding_rod_query.server", "--host", "0.0.0.0", "--port", "8000"]
