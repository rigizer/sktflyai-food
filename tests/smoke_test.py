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
for path in ('/static/style.css', '/static/admin.css', '/static/admin.js'):
    check('정적 파일 ' + path, request(path)[0] == 200)
for path in ('/', '/login', '/static/style.css'):
    with opener.open(BASE_URL + path, timeout=10) as res:
        check('보안 헤더 ' + path, res.headers['X-Content-Type-Options'] == 'nosniff'
              and res.headers['X-Frame-Options'] == 'DENY'
              and res.headers['Referrer-Policy'] == 'same-origin')
check('로그인 전 관리자 화면은 로그인으로 이동', request('/admin')[1].endswith('/login'))
check('로그인 전 저장 거부', request('/api/save_meal', save_body)[0] == 401)
check('토큰 없는 로그인 거부', login(PASSWORD, '')[0] == 403)
check('토큰이 틀린 로그인 거부', login(PASSWORD, '틀린 토큰')[0] == 403)
check('거부된 뒤 로그인 안 됨', request('/api/csrf_token')[0] == 401)
check('틀린 비밀번호 거부', login(PASSWORD + 'x')[1].endswith('/login'))
check('로그인', login(PASSWORD)[1].endswith('/admin'))

token = json.loads(request('/api/csrf_token')[2])['csrf_token']
for query, expected in {
    '': ('', ''),
    '?meal_date=2000-01-03&meal_type=lunch': ('2000-01-03', 'lunch'),
    '?meal_date=2000-02-30&meal_type=snack': ('', ''),
    '?meal_date=%22%3E%3Cscript%3E': ('', ''),
}.items():
    status, _, body = request('/admin' + query)
    check('관리자 화면 ' + (query or '기본'), status == 200 and f'data-csrf-token="{token}"' in body
          and 'data-date="%s" data-type="%s"' % expected in body)
check('토큰 없는 저장 거부', request('/api/save_meal', save_body)[0] == 403)
check('토큰이 틀린 저장 거부', save(save_body, 'x' + token)[0] == 403)
check('식단 저장', save(save_body, token)[0] == 200)

for name, value in {
    '없는 날짜': {'meal_date': '2000-02-30'},
    '빈 날짜': {'meal_date': ''},
    '없는 식사 종류': {'meal_type': 'snack'},
    '목록으로 보낸 식사 종류': {'meal_type': ['lunch']},
    '글자가 아닌 메뉴': {'menu': ['쌀밥']},
    '너무 긴 메뉴': {'menu': '밥' * 30000},
}.items():
    status, _, body = save(json.dumps(MEAL | value).encode(), token)
    check(name + ' 저장 거부', status == 400 and json.loads(body)['status'] == 'error')
check('JSON이 아닌 저장 거부', save(b'{', token)[0] == 400)

for menu in ('', '미운영', '<b>돈까스</b> & 우동 🍜', '안내\r\n\r\n내일은 쉽니다', '밥' * 20000):
    meal = {'meal_date': '2000-01-04', 'meal_type': 'dinner', 'menu': menu}
    status = save(json.dumps(meal).encode(), token)[0]
    body = request('/api/get_meal?date=2000-01-04&type=dinner')[2]
    check('메뉴 그대로 저장: ' + repr(menu[:12]), status == 200 and json.loads(body)['menu'] == menu)

# 관리자 화면은 토·일 메뉴를 날짜별 조회의 today_menu로 불러온다.
weekend = {'meal_date': '2000-01-08', 'meal_type': 'breakfast', 'menu': '토요일 메뉴'}
check('주말 식단 저장', save(json.dumps(weekend).encode(), token)[0] == 200)
data = json.loads(request('/api/get_menu_data?view_date=2000-01-08')[2])
check('주말 식단 조회', data['view_date'] == '2000-01-08' and data['today_menu']['breakfast'] == weekend['menu']
      and '2000-01-03' in data['weekly_menu'])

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
