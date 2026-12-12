#!/usr/bin/env bash
# Registers the runner once, keeps its credentials in /runner-state, then runs it.
#
#   GITHUB_URL       repository or organization URL, e.g. https://github.com/owner/repo
#   RUNNER_TOKEN     registration token (Settings > Actions > Runners > New runner); only needed
#                    the first time, it expires after one hour
#   RUNNER_NAME      defaults to the container host name
#   RUNNER_LABELS    extra labels; self-hosted, Linux and X64 are always added
#   RUNNER_REPLACE   "true" replaces a runner of the same name already registered on GitHub
set -Eeuo pipefail

cd /home/runner
state=/runner-state
files=(.runner .credentials .credentials_rsaparams)

# Named volumes are created by whichever service mounts them first (docker:dind runs as root).
sudo chown runner:runner "${state}" /opt/dataops-ci /home/runner/_work

# Client certificates of the docker:dind service, readable by the runner user.
if [[ -n "${DOCKER_CERT_PATH:-}" && -d "${DOCKER_CERT_PATH}" ]]; then
  mkdir -p /home/runner/.docker-tls
  sudo install -o runner -g runner -m 0600 "${DOCKER_CERT_PATH}"/{ca,cert,key}.pem /home/runner/.docker-tls/
  export DOCKER_CERT_PATH=/home/runner/.docker-tls
fi

# Jobs need the docker:dind service; fail here rather than in the first job.
for _ in $(seq 1 60); do
  docker info >/dev/null 2>&1 && break
  sleep 2
done
if ! server="$(docker version --format '{{.Server.Version}}' 2>&1)"; then
  echo "dataops-runner: docker daemon not reachable at ${DOCKER_HOST:-}: ${server}" >&2
  exit 1
fi
echo "dataops-runner: docker daemon ready (${server})"

if [[ -f "${state}/.runner" ]]; then
  for file in "${files[@]}"; do cp "${state}/${file}" "./${file}"; done
  echo "dataops-runner: using the registration stored in ${state}"
else
  : "${GITHUB_URL:?set GITHUB_URL to the repository or organization URL}"
  if [[ -z "${RUNNER_TOKEN:-}" ]]; then
    echo "dataops-runner: set RUNNER_TOKEN to a registration token from GitHub:" >&2
    echo "  ${GITHUB_URL}/settings/actions/runners/new" >&2
    exit 64
  fi
  replace=()
  [[ "${RUNNER_REPLACE:-false}" == "true" ]] && replace=(--replace)
  # The token goes through the environment, not argv; the runner masks it in its logs.
  ACTIONS_RUNNER_INPUT_TOKEN="${RUNNER_TOKEN}" ./config.sh \
    --unattended \
    --url "${GITHUB_URL}" \
    --name "${RUNNER_NAME:-$(hostname)}" \
    --labels "${RUNNER_LABELS:-dataops}" \
    --work _work \
    "${replace[@]}"
  for file in "${files[@]}"; do cp "./${file}" "${state}/${file}"; done
  echo "dataops-runner: registered; credentials stored in ${state}"
fi
unset RUNNER_TOKEN


exec ./run.sh
