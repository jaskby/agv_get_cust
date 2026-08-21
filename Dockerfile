FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN groupadd --system --gid 10001 leadagent \
    && useradd --system --uid 10001 --gid leadagent --home-dir /app --shell /usr/sbin/nologin leadagent \
    && mkdir -p /data /backups \
    && chown leadagent:leadagent /app /data /backups

COPY pyproject.toml README.md ./
COPY lead_agent ./lead_agent
COPY scripts ./scripts
RUN python -m pip install --no-cache-dir .

USER leadagent

VOLUME ["/data", "/backups"]
EXPOSE 8000

CMD ["uvicorn", "lead_agent.web.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
