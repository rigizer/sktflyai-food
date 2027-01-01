"""실행 중인 앱의 로그인 제한을 확인한다. 끝나면 로그인이 제한되므로 운영 서버에는 쓰지 않는다.

제한 기록이 없는 상태에서 실행한다. 다시 실행하려면 login_failures 테이블을 비운다.
"""
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import Cookie, CookieJar

BASE_URL = os.environ.get('BASE_URL', 'http://127.0.0.1:5000')
USERNAME = os.environ['ADMIN_USERNAME']
PASSWORD = os.environ['ADMIN_PASSWORD']
WRONG = PASSWORD + 'x'
CLIENT_LIMIT = 10
PEER_LIMIT = 50


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Browser:
    def __init__(self, address, **headers):
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPCookieProcessor(self.jar))
        self.headers = {'X-Forwarded-For': address, **headers}

    def request(self, path, form=None):
        data = urllib.parse.urlencode(form).encode() if form else None
        try:
            res = self.opener.open(urllib.request.Request(BASE_URL + path, data, self.headers), timeout=30)
        except urllib.error.HTTPError as e:
            res = e
        with res:
            return res.status, res.headers, res.read().decode('utf-8')

    def login(self, password, username=USERNAME):
        # 로그인 화면의 숨은 입력값까지 브라우저처럼 함께 보낸다.
        form = {}
        for tag in re.findall(r'<input[^>]*type="hidden"[^>]*>', self.request('/login')[2]):
            attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag))
            form[attrs['name']] = attrs.get('value', '')
        return self.request('/login', {**form, 'username': username, 'password': password})


def check(name, ok):
    print(('통과' if ok else '실패') + ': ' + name)
    if not ok:
        raise SystemExit(1)


def logged_in(result):
    return result[0] == 302 and result[1]['Location'].endswith('/admin')


# 로그인과 쿠키
admin = Browser('192.0.2.1')
result = admin.login(PASSWORD)
cookies = result[1].get_all('Set-Cookie')
check('로그인', logged_in(result))
check('쿠키 속성', len(cookies) == 2 and all('HttpOnly' in c and 'SameSite=Lax' in c for c in cookies))
check('HTTP에서는 Secure 없음', not any('Secure' in c for c in cookies))
check('로그인 유지', admin.request('/admin')[0] == 200)
admin.request('/logout')

result = Browser('192.0.2.2', **{'X-Forwarded-Proto': 'https'}).login(PASSWORD)
check('HTTPS에서는 Secure 있음', all('Secure' in c for c in result[1].get_all('Set-Cookie')))

check('72바이트가 넘는 비밀번호 거부', Browser('192.0.2.3').login('a' * 100)[0] == 200)
failures = 1

# 성공하면 실패 기록을 지운다. 기기 쿠키 없이 같은 주소로 다시 시도한다.
for _ in range(CLIENT_LIMIT - 1):
    Browser('192.0.2.4').login(WRONG)
failures += CLIENT_LIMIT - 1
check('한도 직전 로그인', logged_in(Browser('192.0.2.4').login(PASSWORD)))
check('성공 뒤 실패 횟수 초기화', all(Browser('192.0.2.4').login(WRONG)[0] == 200 for _ in range(2)))
failures += 2

# 접속자별 제한. 있는 계정과 없는 계정의 응답이 같아야 한다.
blocked = []
for address, username in (('192.0.2.5', USERNAME), ('192.0.2.6', 'no-such-user')):
    statuses = [Browser(address).login(WRONG, username)[0] for _ in range(CLIENT_LIMIT)]
    failures += CLIENT_LIMIT
    check('한도까지는 일반 실패', statuses == [200] * CLIENT_LIMIT)
    blocked.append(Browser(address).login(WRONG, username))
check('한도를 넘으면 429', all(b[0] == 429 and '로그인 시도가 너무 많습니다' in b[2] for b in blocked))
check('남은 시간 안내', all(0 < int(b[1]['Retry-After']) <= 900 for b in blocked))
check('제한 중에는 맞는 비밀번호도 거부', Browser('192.0.2.5').login(PASSWORD)[0] == 429)
check('앞쪽 주소를 꾸며도 제한 유지', Browser('203.0.113.9, 192.0.2.5').login(PASSWORD)[0] == 429)
forged = Browser('192.0.2.5')
forged.jar.set_cookie(Cookie(0, 'login_device', 'abc', None, False, urllib.parse.urlsplit(BASE_URL).hostname,
                             False, False, '/', True, False, None, True, None, None, {}))
check('꾸민 기기 쿠키 무시', forged.login(PASSWORD)[0] == 429)
check('다른 접속자는 로그인 가능', logged_in(Browser('192.0.2.7').login(PASSWORD)))

# 주소를 매번 바꿔도 전체 한도에서 막힌다.
passed = 0
while passed <= PEER_LIMIT and Browser(f'198.51.100.{passed}').login(WRONG)[0] == 200:
    passed += 1
check('주소를 바꿔도 전체 한도에서 제한', passed > 0 and failures + passed <= PEER_LIMIT)
check('전체 제한 중 새 기기 거부', Browser('192.0.2.8').login(PASSWORD)[0] == 429)
check('전체 제한 중에도 쓰던 기기는 로그인 가능', logged_in(admin.login(PASSWORD)))
