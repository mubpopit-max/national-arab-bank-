FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    PROMASTER_DATABASE=/data/promaster.db \
    PROMASTER_UPLOAD_FOLDER=/data/uploads \
    EMPIRE_IMAGE_DIR=/data/uploads/store

WORKDIR /app

RUN useradd --create-home --uid 10001 appuser && mkdir -p /data/uploads/store /app/static/uploads
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt
COPY --chown=appuser:appuser . .
RUN chown -R appuser:appuser /data /app

USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/store/healthz', timeout=4)" || exit 1
CMD ["sh", "-c", "gunicorn --workers 2 --timeout 60 --bind 0.0.0.0:${PORT} wsgi:app"]
