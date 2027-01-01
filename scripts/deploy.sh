#!/usr/bin/env bash
# 앱 컨테이너만 새 이미지로 교체하고, 상태 확인에 실패하면 이전 이미지로 되돌린다.
# 서버에 설치해 두고 배포 전용 SSH 키의 강제 명령으로 실행한다.
#   사용법: deploy.sh <compose 파일이 있는 경로>
#   표준 입력: 이미지 digest, 레지스트리 계정, 레지스트리 토큰을 한 줄씩
set -euo pipefail
umask 077

IMAGE_REPO=ghcr.io/rigizer/sktflyai-food
CONTAINER=sktflyai-food-app
SERVICE=app
COMPOSE_FILE=docker-compose-food.yml
PREVIOUS=$CONTAINER:previous

# 접속이 끊겨도 교체나 되돌리기를 끝까지 진행한다.
trap '' HUP PIPE

# Actions 로그는 공개되므로 자세한 출력은 서버의 파일에만 남긴다.
exec 3>&1 >"$(dirname "$0")/last-deploy.log" 2>&1

say() {
  echo "$1"
  echo "$1" >&3 || true
}

fail() {
  say "$1"
  exit 1
}

image_id() {
  docker image inspect -f '{{.Id}}' "$1"
}

pull_image() {
  # 서버의 기존 docker 로그인 정보를 건드리지 않도록 임시 설정을 쓴다.
  local config result=0
  config=$(mktemp -d)
  {
    printf '%s' "$REGISTRY_TOKEN" |
      DOCKER_CONFIG=$config docker login ghcr.io -u "$REGISTRY_USER" --password-stdin &&
      DOCKER_CONFIG=$config docker pull --quiet "$IMAGE"
  } || result=1
  rm -rf "$config"
  return "$result"
}

# 지정한 이미지로 앱 컨테이너만 다시 만든다.
start_app() {
  docker tag "$1" "$LOCAL_IMAGE" &&
    docker compose -p "$PROJECT" -f "$COMPOSE_FILE" \
      up -d --no-deps --no-build --force-recreate "$SERVICE"
}

# 이미지가 바뀌었는지, DB 조회까지 되는지 확인한다.
healthy() {
  local expected
  expected=$(image_id "$1") || return 1
  for _ in $(seq 1 30); do
    if [ "$(docker inspect -f '{{.Image}}' "$CONTAINER")" = "$expected" ] &&
      docker exec "$CONTAINER" python -c \
        "import urllib.request as r; r.urlopen('http://127.0.0.1:5000/api/get_menu_data', timeout=5)"; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# 이 앱의 배포 이미지 중 현재와 직전 것만 남긴다.
remove_old_images() {
  local keep_new keep_previous ref id
  keep_new=$(image_id "$IMAGE")
  keep_previous=$(image_id "$PREVIOUS")
  docker images --digests --format '{{.Repository}}@{{.Digest}}' "$IMAGE_REPO" | while read -r ref; do
    id=$(image_id "$ref") || continue
    if [ "$id" != "$keep_new" ] && [ "$id" != "$keep_previous" ]; then
      docker rmi "$ref"
    fi
  done
}

read -r DIGEST
read -r REGISTRY_USER
read -r REGISTRY_TOKEN
exec </dev/null

[[ $DIGEST =~ ^sha256:[0-9a-f]{64}$ ]] || fail "이미지 digest 형식이 올바르지 않습니다."
IMAGE=$IMAGE_REPO@$DIGEST

cd "$1" || fail "배포 경로로 이동하지 못했습니다."
if [ ! -f .env ] || [ ! -f "$COMPOSE_FILE" ]; then
  fail "배포 경로에 .env 또는 compose 파일이 없습니다."
fi
docker inspect "$CONTAINER" >/dev/null || fail "실행 중인 앱 컨테이너가 없습니다. 첫 실행은 서버에서 직접 합니다."

PROJECT=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$CONTAINER")
LOCAL_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$CONTAINER")
CURRENT=$(docker inspect -f '{{.Image}}' "$CONTAINER")

pull_image || fail "이미지를 받지 못했습니다. 앱은 그대로 둡니다."
if [ "$CURRENT" != "$(image_id "$IMAGE")" ]; then
  docker tag "$CURRENT" "$PREVIOUS"
fi

if start_app "$IMAGE" && healthy "$IMAGE"; then
  remove_old_images || say "오래된 이미지를 정리하지 못했습니다."
  say "배포했습니다."
  exit 0
fi

say "새 이미지가 정상 동작하지 않아 이전 이미지로 되돌립니다."
docker logs --tail 50 "$CONTAINER" || true
if start_app "$CURRENT" && healthy "$CURRENT"; then
  fail "이전 이미지로 되돌렸습니다."
fi
fail "되돌리기에도 실패했습니다. 서버를 직접 확인해야 합니다."
