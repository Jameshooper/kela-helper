# The base image is pinned by digest (the multi-arch index), so a rebuild gets the same Python and Debian.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fin tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 1000 --home-dir /nonexistent --shell /usr/sbin/nologin kela
WORKDIR /app
# Dependencies only from the lock file, each checked against its hash.
COPY requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock && rm /tmp/requirements.lock
COPY app/ /app/
RUN pip install --no-cache-dir --no-deps /app
# The Kela integration, installed into Home Assistant's config folder at start-up (run.sh).
COPY integration/ /integration/
COPY run.sh /run.sh
RUN chmod 0755 /run.sh
CMD ["/run.sh"]
