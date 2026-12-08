# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TUNIREMIT_DATA_DIR=/var/lib/tuniremit \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi \
    && pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 1000 --create-home app \
    && install -d -o app -g app /var/lib/tuniremit /app/public

COPY --chown=app:app . .
USER app
CMD ["python", "scripts/run_lab.py"]
