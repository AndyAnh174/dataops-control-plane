# Self-hosted GitHub Actions runner for compose.runner.yaml.
#
# The official runner image plus what DataOps pipelines expect on the runner: python3, uv and the
# docker compose plugin (the image ships the docker CLI and buildx). Docker itself is a separate
# docker:dind service, so jobs never touch the host's Docker.
FROM ghcr.io/astral-sh/uv:0.11.33 AS uv

FROM ghcr.io/actions/actions-runner:2.339.0

ARG TARGETARCH
ARG COMPOSE_VERSION=5.8.1

USER root

RUN apt-get update \
    && apt-get install --yes --no-install-recommends python3 python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN case "${TARGETARCH:-amd64}" in \
        amd64) COMPOSE_ARCH=x86_64 ;; \
        arm64) COMPOSE_ARCH=aarch64 ;; \
        *) echo "unsupported architecture ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && base="https://github.com/docker/compose/releases/download/v${COMPOSE_VERSION}" \
    && curl -fsSL -o /tmp/docker-compose "${base}/docker-compose-linux-${COMPOSE_ARCH}" \
    && curl -fsSL -o /tmp/docker-compose.sha256 "${base}/docker-compose-linux-${COMPOSE_ARCH}.sha256" \
    && echo "$(cut -d' ' -f1 /tmp/docker-compose.sha256)  /tmp/docker-compose" | sha256sum --check --strict \
    && install -o root -g root -m 0755 /tmp/docker-compose /usr/local/lib/docker/cli-plugins/docker-compose \
    && rm /tmp/docker-compose /tmp/docker-compose.sha256

COPY --from=uv /uv /uvx /usr/local/bin/
COPY entrypoint.sh /usr/local/bin/dataops-runner-entrypoint

# /opt/dataops-ci is shared with the docker:dind service at the same path, so files a job writes
# there can be bind-mounted into the containers it starts (deploy configs, scanner caches).
RUN chmod 0755 /usr/local/bin/dataops-runner-entrypoint \
    && mkdir -p /opt/dataops-ci /runner-state \
    && chown runner:runner /opt/dataops-ci /runner-state

USER runner

ENTRYPOINT ["/usr/local/bin/dataops-runner-entrypoint"]
