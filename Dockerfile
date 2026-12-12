# ARCH V3 — Railway image.
# Same interpreter as the Actions workflow (3.11) so a migration does not drag
# in a version change on top of everything else.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data

WORKDIR /app

# tgcrypto publishes manylinux wheels for cp311, gcc is only the fallback when
# the wheel is missing for the platform.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY . .

RUN chmod +x /app/docker-entrypoint.sh \
    && mkdir -p /data/sessions /data/logs

# Railway mounts its own volume at /data; a docker VOLUME instruction is
# rejected by its validator, so the directory is all this image declares.

# the bot flushes its JSON stores on every mutation; SIGTERM is enough for a
# clean redeploy
STOPSIGNAL SIGTERM

ENTRYPOINT ["/app/docker-entrypoint.sh"]
