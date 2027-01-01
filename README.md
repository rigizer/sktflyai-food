# sktflyai-food

SKT FLY AI Challenger 교육생들에게 구내식당 식단표를 알려주는 웹 애플리케이션입니다.

배포 주소: https://sktfood.codespeed.duckdns.org

## 화면

### PC 주간 식단

| 라이트 모드 | 다크 모드 |
| --- | --- |
| <img src="docs/images/pc-week-light.png" alt="PC 주간 식단 화면, 라이트 모드"> | <img src="docs/images/pc-week-dark.png" alt="PC 주간 식단 화면, 다크 모드"> |

### 모바일 일간 식단

| 라이트 모드 | 다크 모드 |
| --- | --- |
| <img src="docs/images/mobile-day-light.png" alt="모바일 일간 식단 화면, 라이트 모드" width="320"> | <img src="docs/images/mobile-day-dark.png" alt="모바일 일간 식단 화면, 다크 모드" width="320"> |

### 메뉴 관리

| 라이트 모드 | 다크 모드 |
| --- | --- |
| <img src="docs/images/menu-manage-light.png" alt="메뉴 관리 화면, 라이트 모드"> | <img src="docs/images/menu-manage-dark.png" alt="메뉴 관리 화면, 다크 모드"> |

## 기능

- PC에서는 월요일부터 금요일까지 한 주 식단을, 모바일에서는 하루 식단을 보여줍니다.
- 이전 주와 다음 주로 이동할 수 있고, 모바일에서는 하루씩 넘기거나 날짜를 직접 고를 수 있습니다.
- 기기 설정에 따라 라이트 모드와 다크 모드로 표시됩니다.
- 관리자는 로그인한 뒤 주간표에서 칸을 눌러 메뉴를 고치고, 바뀐 칸만 한 번에 저장합니다.
- 로그인에 여러 번 실패하면 최대 15분 동안 로그인이 제한됩니다.
- `GET /api/YYYY-MM-DD`로 해당 날짜의 아침, 점심, 저녁 메뉴를 JSON으로 받을 수 있습니다.

## 기술 스택

- 백엔드: Python 3.15, Flask, Gunicorn, PyMySQL
- 데이터베이스: MariaDB 12.3 LTS
- 프론트엔드: Jinja2 템플릿, JavaScript, Bootstrap 5
- 실행 환경: Docker, Docker Compose

## 로컬 실행

Docker와 Docker Compose가 필요합니다.

```bash
git clone https://github.com/rigizer/sktflyai-food.git
cd sktflyai-food
cp .env.example .env
```

`.env`의 값을 채운 뒤 실행합니다.

```bash
docker network create sanarae
docker compose -f docker-compose-food.yml up -d --build
```

http://localhost:5000 에서 식단 화면을, http://localhost:5000/login 에서 관리자 로그인 화면을 볼 수 있습니다. 테이블과 관리자 계정은 앱이 처음 실행될 때 만들어집니다.

## 환경 변수

| 이름 | 설명 | 준비 방법 |
| --- | --- | --- |
| `DB_HOST` | DB 주소 | Docker Compose로 실행하면 자동으로 지정됩니다. 앱만 따로 실행할 때 채웁니다. |
| `DB_ROOT_PASSWORD` | MariaDB root 비밀번호 | `openssl rand -hex 24`로 생성 |
| `DB_DATABASE` | 사용할 DB 이름 | 직접 정함 |
| `DB_USER` | 앱이 사용할 DB 계정 | 직접 정함 |
| `DB_PASSWORD` | 앱이 사용할 DB 비밀번호 | `openssl rand -hex 24`로 생성 |
| `ADMIN_USERNAME` | 관리자 아이디 | 직접 정함 |
| `ADMIN_PASSWORD` | 관리자 비밀번호 | 직접 정함 |
| `SECRET_KEY` | 세션 서명 키 | `openssl rand -hex 32`로 생성 |

`.env`는 저장소에 커밋하지 않습니다.

## CI/CD

푸시와 PR마다 GitHub Actions에서 이미지를 빌드하고 주요 기능을 검사합니다. `main`은 검사를 통과하면 자동으로 배포됩니다. 설정 방법은 [배포 문서](docs/deploy.md)에 있습니다.

## 라이선스

[MIT License](LICENSE)
