# 배포

`main`이 CI를 통과하면 이미지를 빌드해 GHCR에 올리고, 서버의 앱 컨테이너만 새 이미지로 교체합니다. 교체한 앱이 정상 응답하지 않으면 직전 이미지로 되돌리고 워크플로를 실패로 끝냅니다. DB 컨테이너와 데이터, 서버의 `.env`는 건드리지 않습니다.

## 저장소 설정

Settings > Secrets and variables > Actions에 등록합니다.

| 종류 | 이름 | 준비 방법 |
| --- | --- | --- |
| Variable | `DEPLOY_ENABLED` | `true`일 때만 배포합니다. 배포를 멈추려면 다른 값으로 바꿉니다. |
| Secret | `DEPLOY_HOST` | 서버 주소 |
| Secret | `DEPLOY_USER` | 서버의 배포 계정 |
| Secret | `DEPLOY_SSH_KEY` | `ssh-keygen -t ed25519 -N "" -f <파일>`로 만든 배포 전용 개인 키 |
| Secret | `DEPLOY_KNOWN_HOSTS` | `ssh-keyscan -t ed25519 <서버 주소>` 결과. 서버의 `/etc/ssh/ssh_host_ed25519_key.pub`와 같은지 확인한 뒤 등록합니다. |

GHCR에 올리고 받을 때는 실행마다 발급되는 `GITHUB_TOKEN`을 쓰므로 따로 등록할 값이 없습니다.

## 서버 준비

1. 서버에서 compose로 앱과 DB를 먼저 실행해 둡니다. 배포는 실행 중인 앱 컨테이너를 교체합니다.
2. `scripts/deploy.sh`를 서버에 복사하고 실행 권한을 줍니다. 이 파일을 고치면 서버에도 다시 복사해야 합니다.
3. 배포 계정의 `authorized_keys`에 공개 키를 추가합니다. 이 키로는 배포 스크립트만 실행되도록 제한합니다.

```
restrict,command="<deploy.sh 경로> <compose 파일이 있는 경로>" ssh-ed25519 <공개 키>
```

자세한 배포 로그는 서버의 `deploy.sh` 옆 `last-deploy.log`에 남습니다.
