FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install dependencies first for better layer caching.
COPY pyproject.toml README.md ./
COPY etl ./etl
RUN pip install .

COPY . .
# The etl package is installed into site-packages; SQL, docs and benchmarks are read from /app.
ENV DATAPULSE_HOME=/app
RUN pip install --no-deps . \
    && useradd --create-home --uid 10001 datapulse \
    && chown -R datapulse:datapulse /app
USER datapulse

EXPOSE 8501
CMD ["datapulse", "--help"]
