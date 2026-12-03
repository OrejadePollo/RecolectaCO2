FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    Django==5.0.6 \
    psycopg2-binary==2.9.9 \
    gunicorn==22.0.0 \
    openpyxl==3.1.5 \
    "qrcode[pil]==7.4.2"

COPY . /app/