FROM python:3.12-slim-bookworm

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMD_CONTAINER=1 TMD_PROFILE_DIR=/state/profile \
    TMD_BOT_CONFIG=/app/sessions/bot.yaml
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=4 update \
    && apt-get install -y --no-install-recommends rclone ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 /state /keys sessions downloads temp log rclone \
    && ln -s /usr/bin/rclone /app/rclone/rclone

COPY requirements/runtime.txt ./requirements/
RUN python -m pip install --retries 5 --no-cache-dir -r requirements/runtime.txt

COPY requirements/engine.txt ./requirements/
# The CI job must supply the candidate. Never silently substitute a public build.
ARG TMD_WHEEL_SOURCE=pypi
RUN --mount=type=bind,target=/src,readonly \
    case "$TMD_WHEEL_SOURCE" in \
      candidate) python -m pip install --no-cache-dir --only-binary=:all: --no-index --find-links=/src/wheelhouse -r requirements/engine.txt ;; \
      pypi) python -m pip install --no-cache-dir --only-binary=:all: -r requirements/engine.txt ;; \
      *) exit 2 ;; \
    esac && python -m pip check

COPY module/ ./module/
COPY utils/ ./utils/
COPY examples/config.example.yaml examples/config.full.example.yaml examples/data.example.yaml ./examples/
COPY media_downloader.py LICENSE ./
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/tmd-entrypoint
ENTRYPOINT ["/usr/local/bin/tmd-entrypoint"]
CMD ["python", "media_downloader.py"]
