# TravelBook application image: one image for the web and the worker process.
# Build context is the repository root (see .dockerignore). Every base image is
# pinned by digest; the versions are listed in docs/decisions.md.

# uv comes from its official image.
FROM ghcr.io/astral-sh/uv:0.13.8@sha256:5cc1805e2426484abca4ad46ea783bab281fdb225fd82d8ce6d66a81254bac85 AS uv

# ---- builder: locked dependencies and the pinned fonts ----------------------
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: they change far less often than the code. ``--locked``
# also fails when pyproject.toml and uv.lock disagree.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project
# Fonts: SIL Open Font License files from fixed upstream commits, verified by
# hash so that line breaks cannot differ between environments (ADR-0004).
COPY tools/fetch_fonts.py /tmp/fetch_fonts.py
RUN python /tmp/fetch_fonts.py --target /opt/travelbook/fonts

# ---- runtime: unprivileged, production settings -----------------------------
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DJANGO_SETTINGS_MODULE=travelbook.settings.production \
    TRAVELBOOK_FONT_ROOT=/opt/travelbook/fonts \
    MEDIA_ROOT_PRIVATE=/app/private-media \
    PATH="/app/.venv/bin:$PATH"
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin travelbook
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /opt/travelbook/fonts /opt/travelbook/fonts
COPY deploy/entrypoint.sh /app/deploy/entrypoint.sh
# Code and dependencies belong to root: the application can read, not write.
COPY . /app
RUN mkdir -p /app/private-media /app/staticfiles \
    && chown travelbook:travelbook /app/private-media \
    && chmod 755 /app/deploy/entrypoint.sh
# The directory the command below names for gunicorn's own files
# (--worker-tmp-dir, and XDG_RUNTIME_DIR of the web service): the image
# carries it, made for the application user and closed for everybody else,
# so the command works wherever the image runs -- in production the tmpfs
# of the web service (ruling N2) is mounted over it, and in the CI stack of
# compose.yaml gunicorn writes here on the file system of the container
# (found by the sixth round: the docker job died on the missing directory).
RUN install -d --mode=0700 --owner=travelbook --group=travelbook /run/gunicorn
# The static files of this exact code are collected at build time and carried
# by the image (ruling Y2): the web process reads them, and what it writes at
# its start -- gunicorn's heartbeat and control socket -- goes to the tmpfs
# the compose file mounts at /run/gunicorn (ruling N2). The start-up
# validation runs in every process, so the collection
# needs a signing key and a host; the key is generated for this one build,
# signs no session and is carried in no layer of the image.
RUN key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" && \
    DJANGO_SECRET_KEY="$key" ALLOWED_HOSTS=localhost \
    python manage.py collectstatic --noinput --clear
USER travelbook
EXPOSE 8000
ENTRYPOINT ["/app/deploy/entrypoint.sh"]
# --timeout 900 admits one maximum upload of the proxy cap (256 MiB) on a
# slow link at half a mebibyte per second, with time to answer; with three
# sync workers a longer ceiling would only hide a stuck request longer. The
# numbers and their reasons are in ADR-0054. --forwarded-allow-ips="*"
# trusts the forwarded headers on every address of the Compose network,
# which holds our containers only: the proxy overwrites them, and web
# publishes no port. --worker-tmp-dir keeps the heartbeat file of the
# workers off the read-only root: it lives on the tmpfs the production
# compose file mounts at /run/gunicorn, where the socket of gunicorn's
# control server goes too, through the XDG_RUNTIME_DIR of the web service
# (ruling N2). The image carries the directory itself (mode 0700, the
# application user's), so the command runs wherever the image does -- the
# CI stack of compose.yaml has no tmpfs and no read-only root (V1).
CMD ["gunicorn", "travelbook.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "1", "--timeout", "900", "--graceful-timeout", "30", "--forwarded-allow-ips", "*", "--worker-tmp-dir", "/run/gunicorn", "--access-logfile", "-", "--error-logfile", "-"]
