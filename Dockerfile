# --- frontend build ---
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
# ci, not install: a drifted lockfile must fail the build, not silently re-resolve
# the dependency tree of a reproducibility-sensitive image.
RUN npm ci --silent
COPY frontend/ ./
RUN npm run build

# --- runtime ---
FROM python:3.12-slim
WORKDIR /app
# GDAL, which reads the images, takes this one from the system, and the slim image has none.
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*
# The frozen set pins every transitive dependency to a version that passed the
# test suite; requirements.txt remains the loose floor for local dev.
COPY requirements-frozen.txt .
RUN pip install --no-cache-dir --default-timeout=120 --retries=10 -r requirements-frozen.txt
# Some of these are first needed when an image comes in. Notice here that one does not load.
RUN python -c "import rasterio.warp, pyproj, scipy.ndimage, shapely, skimage.measure, PIL.Image"
# Snitch runs as this user. The entrypoint starts as root only to hand it the data directory.
RUN useradd --uid 1000 --create-home snitch && mkdir -p /data && chown snitch:snitch /data
COPY --chmod=755 scripts/docker-entrypoint.sh /usr/local/bin/
COPY snitch/ ./snitch/
COPY recipes/ ./recipes/
COPY README.md BUILD.md config.yaml ./
COPY --from=ui /ui/dist ./frontend/dist
# Written into evidence bundles, so that a result can be traced to the code behind it:
#   docker compose build --build-arg SNITCH_COMMIT="$(git rev-parse HEAD)"
ARG SNITCH_COMMIT=
ENV SNITCH_COMMIT=$SNITCH_COMMIT SNITCH_DATA_DIR=/data
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "snitch.api:app", "--host", "0.0.0.0", "--port", "8000"]
