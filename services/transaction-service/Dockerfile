# Transaction Service: built, shipped and scaled independently of the other services.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8002

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY transaction_service ./transaction_service
RUN useradd --create-home --uid 10001 appuser && mkdir -p /app/.data && chown -R appuser:appuser /app
USER appuser

EXPOSE 8002
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8002'), timeout=3)" || exit 1

# Render injects $PORT; locally it defaults to 8002.
CMD ["sh", "-c", "exec uvicorn transaction_service.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*' --no-access-log"]
