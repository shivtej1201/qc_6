# QC V6 — one image, several entry points.  docker build -t qc6 .
# The Playwright image of the same version as requirements.txt's playwright pin, so its browsers are the ones that
# Playwright drives. Ubuntu 24.04 (noble) has Python 3.12; QC needs 3.11+ (pyproject.toml requires-python).
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY qc6 /app/qc6
COPY engine /app/engine
COPY web/dist /app/web/dist
ENV PYTHONPATH=/app:/app/engine QC6_DATA_DIR=/data
# A container is reached over the network, so it signs people in (QC6_AUTH=local). QC6_AUTH=dev (no sign-in) only
# answers callers on loopback, which a published container port never is (qc6/host_guard.py).
ENV QC6_AUTH=local
RUN useradd -m qc && mkdir -p /data && chown qc /data
USER qc
EXPOSE 8003
CMD ["uvicorn", "qc6.api.app:app", "--host", "0.0.0.0", "--port", "8003"]
