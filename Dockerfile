FROM node:20-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 KINTEL_WEB_DIST=/app/web/dist KINTEL_DATA_DIR=/data
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home /data kintel
WORKDIR /app
COPY pyproject.toml ./
COPY kintel ./kintel
RUN pip install --no-cache-dir .
COPY --from=web /web/dist ./web/dist
USER kintel
VOLUME ["/data"]
ENTRYPOINT ["kintel"]
CMD ["worker"]
