FROM node:24.19.0-bookworm-slim@sha256:a9f5f7c91a432850b2a8a7797adf5eadb6c733ceed61167806cee7ea7fbc29df AS ui
WORKDIR /src
ENV NEXT_TELEMETRY_DISABLED=1
COPY dashboard/package*.json ./
RUN npm ci
COPY dashboard/ ./
RUN npm run build

FROM python:3.11.18-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
ARG OBS_BUILD_REV=unknown
LABEL org.opencontainers.image.title="Observation host" \
      org.opencontainers.image.version="0.7.0-rc.1" \
      org.opencontainers.image.revision="${OBS_BUILD_REV}"
ENV OBS_BUILD_REV=${OBS_BUILD_REV} PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OBS_DEPLOYMENT=/etc/observation/deployment.json
WORKDIR /app
COPY deploy/requirements.lock /app/deploy/requirements.lock
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r deploy/requirements.lock \
    && install -d -m 0700 -o 10001 -g 10001 /var/lib/observation
COPY observation /app/observation
COPY platform_adapters /app/platform_adapters
COPY release.json /app/release.json
COPY config/notifications.example.json /app/config/notifications.example.json
COPY --from=ui /src/out /app/dashboard/out
USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["python", "-m", "observation.production"]
CMD ["serve"]
