# Blender helper: turns one 3D file into pictures, measurements and a .glb (docs/blender-helper.md).
# Pinned base image (multi-arch index digest) and pinned outside files (dist.lock, checked by SHA-256).
# The base image is named once, literally, so Dependabot can read and update it; every other stage builds on it.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS base

# Downloads the pinned files. CI replaces the "dist" stage with its own cache:
#   docker build --build-context dist=<folder holding the files> blender_helper
FROM base AS fetch
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
COPY dist.lock /dist.lock
RUN set -eu; mkdir /dist; cd /dist; \
    grep -v '^#' /dist.lock | while read -r sha name url; do \
      curl -fsSL --proto '=https' --tlsv1.2 -o "$name" "$url"; \
    done

FROM scratch AS dist
COPY --from=fetch /dist/ /

# Checks every pinned file against dist.lock, whichever way it arrived, then unpacks it.
FROM base AS unpack
RUN apt-get update \
 && apt-get install -y --no-install-recommends xz-utils \
 && rm -rf /var/lib/apt/lists/*
COPY dist.lock /dist.lock
RUN --mount=type=bind,from=dist,target=/dist set -eu; \
    grep -v '^#' /dist.lock | while read -r sha name url; do echo "$sha  /dist/$name"; done | sha256sum -c -; \
    tar -xJf /dist/blender-5.2.5-linux-x64.tar.xz -C /opt; \
    mv /opt/blender-5.2.5-linux-x64 /opt/blender; \
    mkdir -p /opt/sqag-helper/addons; \
    /opt/blender/5.2/python/bin/python3.13 -m zipfile -e /dist/add-on-autodesk-3ds-format-v3.0.2.zip /opt/sqag-helper/addons/

FROM base
# Shared libraries the Linux build of Blender loads even in background mode.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 libgl1 libegl1 libglx-mesa0 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=unpack /opt/blender /opt/blender
COPY --from=unpack /opt/sqag-helper/addons /opt/sqag-helper/addons
COPY service.py convert.py client.py /opt/sqag-helper/
RUN ln -s /opt/blender/5.2/python/bin/python3.13 /usr/local/bin/sqag-python \
 && useradd --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin helper \
 && mkdir /scratch && chown helper:helper /scratch && chmod 0700 /scratch
USER 10001:10001
ENV BLENDER_BIN=/opt/blender/blender \
    BLENDER_VERSION=5.2.5 \
    HELPER_SCRATCH=/scratch \
    HELPER_SWEEP_STRAYS=1 \
    HELPER_ADDONS=/opt/sqag-helper/addons \
    PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/sqag-python", "-I", "/opt/sqag-helper/service.py"]
