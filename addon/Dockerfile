FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fin tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY app/ /app/
RUN pip install --no-cache-dir /app gunicorn
COPY run.sh /run.sh
RUN chmod +x /run.sh
CMD ["/run.sh"]
