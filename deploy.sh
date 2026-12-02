#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${ROOT_DIR}/docker/docker-compose.yml"
ENV_FILE="${ROOT_DIR}/docker/.env"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "缺少 ${ENV_FILE}，请先执行: cp docker/.env.example docker/.env 并配置密钥与密码。" >&2
  exit 1
fi

compose() {
  docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" "$@"
}

case "${1:-up}" in
  up)
    compose up -d --build
    ;;
  rebuild)
    compose build --no-cache
    compose up -d
    ;;
  down)
    compose down
    ;;
  logs)
    shift || true
    compose logs -f "$@"
    ;;
  status)
    compose ps
    ;;
  *)
    echo "用法: $0 {up|rebuild|down|logs [service]|status}" >&2
    exit 2
    ;;
esac
