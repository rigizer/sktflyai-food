"""실행 중인 앱의 주요 경로를 확인한다. 식단을 저장하므로 운영 서버에는 쓰지 않는다."""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

BASE_URL = os.environ.get('BASE_URL', 'http://127.0.0.1:5000')
USERNAME = os.environ['ADMIN_USERNAME']
PASSWORD = os.environ['ADMIN_PASSWORD']
MEAL = {'meal_date': '2000-01-03', 'meal_type': 'lunch', 'menu': '쌀밥\n미역국'}

opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))


def request(path, data=None, content_type='application/json', headers=None):
    req = urllib.request.Request(BASE_URL + path, data=data, headers={'Content-Type': content_type, **(headers or {})})
    try:
        with opener.open(req, timeout=10) as res:
            return res.status, res.geturl(), res.read().decode('utf-8')
    except urllib.error.HTTPError as e:
        return e.code, e.url, e.read().decode('utf-8')


def login(password, token=None):
    if token is None:
        token = re.search(r'name="csrf_token" value="([^"]+)"', request('/login')[2]).group(1)
    form = urllib.parse.urlencode({'username': USERNAME, 'password': password, 'csrf_token': token}).encode()
    return request('/login', form, 'application/x-www-form-urlencoded')


def save(body, token):
    return request('/api/save_meal', body, headers={'X-CSRF-Token': token})


def wait_until_ready(timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if request('/login')[0] == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    raise SystemExit('앱이 제한 시간 안에 응답하지 않았습니다.')


def check(name, ok):
    print(('통과' if ok else '실패') + ': ' + name)
    if not ok:
        raise SystemExit(1)


wait_until_ready()
save_body = json.dumps(MEAL).encode()

check('식단 화면', request('/')[0] == 200)
check('스타일 파일', request('/static/style.css')[0] == 200)
check('로그인 전 관리자 화면은 로그인으로 이동', request('/admin')[1].endswith('/login'))
check('로그인 전 저장 거부', request('/api/save_meal', save_body)[0] == 401)
check('토큰 없는 로그인 거부', login(PASSWORD, '')[0] == 403)
check('토큰이 틀린 로그인 거부', login(PASSWORD, '틀린 토큰')[0] == 403)
check('거부된 뒤 로그인 안 됨', request('/api/csrf_token')[0] == 401)
check('틀린 비밀번호 거부', login(PASSWORD + 'x')[1].endswith('/login'))
check('로그인', login(PASSWORD)[1].endswith('/admin'))

token = json.loads(request('/api/csrf_token')[2])['csrf_token']
check('토큰 없는 저장 거부', request('/api/save_meal', save_body)[0] == 403)
check('토큰이 틀린 저장 거부', save(save_body, 'x' + token)[0] == 403)
check('식단 저장', save(save_body, token)[0] == 200)

status, _, body = request('/api/get_meal?date=2000-01-03&type=lunch')
check('관리자 식단 조회', status == 200 and json.loads(body)['menu'] == MEAL['menu'])

request('/logout', headers={'Sec-Fetch-Site': 'cross-site'})
check('다른 사이트에서 온 로그아웃 무시', request('/api/get_recent_meals')[0] == 200)
request('/logout')
check('로그아웃', request('/api/get_recent_meals')[0] == 401)

status, _, body = request('/api/get_menu_data?view_date=2000-01-03')
data = json.loads(body)
check('주간 식단 조회', status == 200 and data['weekly_menu']['2000-01-03']['lunch'] == MEAL['menu'])
check('일간 식단 조회', data['today_menu']['lunch'] == MEAL['menu'])

status, _, body = request('/api/2000-01-03')
check('날짜별 식단 조회', status == 200 and json.loads(body) == {'breakfast': '', 'lunch': MEAL['menu'], 'dinner': ''})
check('잘못된 날짜 거부', request('/api/not-a-date')[0] == 400)
check('YYYY-MM-DD가 아닌 날짜 거부', request('/api/20000103')[0] == 400)
