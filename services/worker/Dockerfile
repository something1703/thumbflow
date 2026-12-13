# syntax=docker/dockerfile:1.7
# Thumbflow worker: linux/arm64 (Graviton), non-root, read-only root filesystem friendly (architecture §9).

ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.2@sha256:069a51314a7bb6031777a9273205fe1b0b19e914ef418207d1338b268df641dd

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
# Dependencies first (cached layer), then the project itself, installed non-editable into /opt/venv.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable \
 && /opt/venv/bin/python -c "import pyvips, thumbnailer.runner; print('libvips', pyvips.version(0), pyvips.version(1), pyvips.version(2))"

FROM ${PYTHON_IMAGE} AS runtime
ARG GIT_SHA=unknown
# Rollback rehearsal only (Phase 3.8): FAULT_MODE=fail_all makes every job fail. Default images are always "none".
ARG FAULT_MODE=none
LABEL org.opencontainers.image.title="thumbflow-worker" \
      org.opencontainers.image.source="https://github.com/something1703/thumbflow" \
      org.opencontainers.image.revision="${GIT_SHA}"
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /tmp --shell /usr/sbin/nologin worker
COPY --from=build --chown=root:root /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VIPS_BLOCK_UNTRUSTED=1 \
    HOME=/tmp \
    GIT_SHA=${GIT_SHA} \
    FAULT_MODE=${FAULT_MODE}
# ECS task volumes start root-owned unless the image declares the path as a VOLUME, in which case Fargate copies the
# image's ownership and mode. /tmp is the only writable path under readonlyRootFilesystem, so hand it to the worker.
RUN chown 10001:10001 /tmp && chmod 1777 /tmp
VOLUME ["/tmp"]
USER 10001:10001
WORKDIR /tmp
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-m", "thumbnailer.health"]
CMD ["python", "-m", "thumbnailer"]
