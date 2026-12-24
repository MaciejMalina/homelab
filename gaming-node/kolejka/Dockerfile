# syntax=docker/dockerfile:1

FROM python:3.12-slim AS baza

ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    TZ=Europe/Warsaw

RUN groupadd --gid "${GID}" kolejka \
    && useradd --uid "${UID}" --gid "${GID}" --create-home --shell /usr/sbin/nologin kolejka \
    && mkdir -p /app /dane /cache /media /run/jarvis-locks \
    && chown -R kolejka:kolejka /app /dane /cache

WORKDIR /app
COPY --chown=kolejka:kolejka kolejka/*.py /app/kolejka/

FROM baza AS serwer
USER kolejka
CMD ["python", "-m", "kolejka.serwer"]

FROM baza AS worker
RUN pip install --no-cache-dir "av<17" faster-whisper
USER kolejka
CMD ["python", "/app/kolejka/worker.py", "--rola", "cpu"]
