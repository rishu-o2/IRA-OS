# IRA-OS brain. Memory lives on the /data volume; secrets come from the environment.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    IRA_DB=/data/ira_memory.db \
    IRA_BACKUP_DIR=/data/backups \
    IRA_HOST=0.0.0.0 \
    IRA_PORT=8765

RUN useradd --create-home --uid 10001 ira && mkdir /data && chown ira:ira /data

WORKDIR /app
COPY requirements.txt .
# pytest is only for development.
RUN grep -v '^pytest' requirements.txt > /tmp/runtime.txt \
    && pip install --no-cache-dir -r /tmp/runtime.txt \
    && rm /tmp/runtime.txt
COPY core core
COPY ira_os ira_os

USER ira
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=3)"
CMD ["python", "-m", "ira_os"]
