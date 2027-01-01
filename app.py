import hmac
import os
import pymysql
import secrets
import time
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from datetime import date, timedelta
from dotenv import load_dotenv
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadSignature, URLSafeTimedSerializer
import bcrypt
import login_limit

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ['SECRET_KEY']
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')

# HTTPS로 들어온 요청에만 Secure를 붙여 HTTP로 실행하는 로컬과 CI에서도 로그인되게 한다.
def is_https():
    return request.is_secure or request.headers.get('X-Forwarded-Proto', '').strip().lower() == 'https'

class SessionInterface(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        return is_https()

app.session_interface = SessionInterface()

# 로그인한 적 있는 기기를 구분하는 쿠키. 로그인 권한은 없고 실패 횟수를 따로 세는 데만 쓴다.
DEVICE_COOKIE = 'login_device'
DEVICE_MAX_AGE = 180 * 24 * 60 * 60
device_serializer = URLSafeTimedSerializer(app.secret_key, salt='login-device')

# 없는 계정도 비밀번호를 확인하는 만큼 시간이 걸리게 할 때 쓴다.
DUMMY_PASSWORD_HASH = bcrypt.hashpw(secrets.token_bytes(16).hex().encode(), bcrypt.gensalt())

MEAL_TYPES = ('breakfast', 'lunch', 'dinner')

# --- Database Connection ---
def get_db_connection():
    for i in range(10): # Retry connection for db startup
        try:
            conn = pymysql.connect(
                host=os.environ.get('DB_HOST'),
                user=os.environ.get('DB_USER'),
                password=os.environ.get('DB_PASSWORD'),
                database=os.environ.get('DB_DATABASE'),
                cursorclass=pymysql.cursors.DictCursor
            )
            return conn
        except pymysql.OperationalError as e:
            print(f"Database connection failed: {e}. Retrying in 3 seconds...")
            time.sleep(3)
    raise Exception("Could not connect to the database.")

# --- Database Initialization ---
def init_db():
    conn = get_db_connection()
    with conn.cursor() as cursor:
        # 워커 여럿이 동시에 처음 시작해도 한 번에 하나씩 준비한다. 잠금은 연결을 닫으면 풀린다.
        cursor.execute("SELECT GET_LOCK('sktflyai_food_init', 60)")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS meals (
                id INT AUTO_INCREMENT PRIMARY KEY,
                meal_date DATE NOT NULL,
                meal_type ENUM('breakfast', 'lunch', 'dinner') NOT NULL,
                menu TEXT,
                UNIQUE KEY (meal_date, meal_type)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INT AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(255) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL
            )
        """)
        login_limit.create_table(cursor)
        # Add default admin user if not exists
        cursor.execute("SELECT * FROM users WHERE username = %s", (os.environ.get('ADMIN_USERNAME'),))
        if cursor.fetchone() is None:
            hashed_password = bcrypt.hashpw(os.environ.get('ADMIN_PASSWORD').encode('utf-8'), bcrypt.gensalt())
            cursor.execute("INSERT INTO users (username, password_hash) VALUES (%s, %s)",
                           (os.environ.get('ADMIN_USERNAME'), hashed_password.decode('utf-8')))
    conn.commit()
    conn.close()

# Initialize the database when the app starts
with app.app_context():
    init_db()

# date.fromisoformat은 Python 3.11부터 20270101 같은 형식도 받으므로 YYYY-MM-DD만 통과시킨다.
def parse_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f'Invalid date format: {value}')
    return parsed

# --- Login Protection ---
def get_device_id():
    try:
        return device_serializer.loads(request.cookies.get(DEVICE_COOKIE, ''), max_age=DEVICE_MAX_AGE)
    except BadSignature:
        return None

def verify_password(user, password):
    password_hash = user['password_hash'].encode('utf-8') if user else DUMMY_PASSWORD_HASH
    # bcrypt는 72바이트까지만 받으므로 더 긴 값은 확인한 뒤 거부한다.
    matched = bcrypt.checkpw(password[:72], password_hash)
    return matched and user is not None and len(password) <= 72

@app.after_request
def remember_device(response):
    if request.endpoint in ('login', 'admin') and 'logged_in' in session and get_device_id() is None:
        response.set_cookie(DEVICE_COOKIE, device_serializer.dumps(secrets.token_hex(16)),
                            max_age=DEVICE_MAX_AGE, secure=is_https(), httponly=True, samesite='Lax')
    return response

# --- CSRF ---
# 토큰은 세션에 두고 따로 만료시키지 않는다. 화면을 오래 열어 두어도 세션이 살아 있으면 그대로 쓸 수 있다.
@app.template_global()
def csrf_token():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_urlsafe(32)
    return session['csrf_token']

def is_valid_csrf_token(token):
    expected = session.get('csrf_token')
    if not expected or not token:
        return False
    return hmac.compare_digest(expected.encode('utf-8'), token.encode('utf-8'))

# --- Response Headers ---
@app.after_request
def set_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    return response

# --- Routes ---
@app.route('/')
def index():
    today = date.today()
    view_date_str = request.args.get('view_date', today.isoformat())
    try:
        view_date = parse_date(view_date_str)
    except (ValueError, TypeError):
        view_date = today

    return render_template('index.html', view_date=view_date)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'logged_in' in session:
        return redirect(url_for('admin'))
    if request.method == 'POST':
        if not is_valid_csrf_token(request.form.get('csrf_token')):
            # 새 토큰이 든 로그인 화면을 돌려주므로 비밀번호만 다시 입력하면 된다.
            return render_template('login.html',
                                   error='로그인 화면이 만료되었습니다. 비밀번호를 다시 입력해 주세요.',
                                   username=request.form.get('username', '')), 403

        username = request.form['username']
        password = request.form['password'].encode('utf-8')
        
        buckets = login_limit.get_buckets(request.remote_addr, request.headers.get('X-Forwarded-For'), get_device_id())
        conn = get_db_connection()
        try:
            wait = login_limit.reserve_attempt(conn, buckets)
            if wait:
                return (render_template('login.html', error=login_limit.wait_message(wait)), 429,
                        {'Retry-After': str(wait)})
            with conn.cursor() as cursor:
                cursor.execute("SELECT * FROM users WHERE username = %s", (username,))
                user = cursor.fetchone()
            authenticated = verify_password(user, password)
            if authenticated:
                login_limit.clear_failures(conn, buckets)
        finally:
            conn.close()

        if authenticated:
            session.clear()
            session['logged_in'] = True
            session['username'] = user['username']
            return redirect(url_for('admin'))
        else:
            return render_template('login.html', error='Invalid credentials')
    return render_template('login.html')

@app.route('/logout')
def logout():
    # 주소 입력, 즐겨찾기, 앱 안의 링크로만 로그아웃한다. 헤더를 보내지 않는 브라우저는 그대로 허용한다.
    if request.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
        return redirect(url_for('index'))
    session.pop('logged_in', None)
    session.pop('username', None)
    return redirect(url_for('index'))

@app.route('/admin', methods=['GET'])
def admin():
    if 'logged_in' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    with conn.cursor() as cursor:
        # For GET request
        meal_date_str = request.args.get('meal_date', date.today().isoformat())
        meal_type = request.args.get('meal_type', 'breakfast')
        
        cursor.execute("SELECT menu FROM meals WHERE meal_date = %s AND meal_type = %s", (meal_date_str, meal_type))
        meal = cursor.fetchone()
        menu_content = meal['menu'] if meal else ''

        cursor.execute("SELECT * FROM meals ORDER BY id DESC LIMIT 10")
        recent_meals = cursor.fetchall()
    conn.close()
    
    return render_template('admin.html', 
                           recent_meals=recent_meals, 
                           today=date.today().isoformat(),
                           selected_date=meal_date_str,
                           selected_type=meal_type,
                           menu_content=menu_content)

@app.route('/api/get_recent_meals', methods=['GET'])
def get_recent_meals():
    if 'logged_in' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    with conn.cursor() as cursor:
        cursor.execute("SELECT id, meal_date, meal_type, menu FROM meals ORDER BY id DESC LIMIT 10")
        recent_meals = cursor.fetchall()
    conn.close()

    # Format meal_date to string for JSON serialization
    for meal in recent_meals:
        meal['meal_date'] = meal['meal_date'].isoformat()
    
    return jsonify(recent_meals)

@app.route('/api/csrf_token', methods=['GET'])
def get_csrf_token():
    if 'logged_in' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    response = jsonify({'csrf_token': csrf_token()})
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/api/save_meal', methods=['POST'])
def save_meal_api():
    if 'logged_in' not in session:
        return jsonify({'status': 'error', 'message': '로그인이 필요합니다.'}), 401

    if not is_valid_csrf_token(request.headers.get('X-CSRF-Token')):
        return jsonify({
            'status': 'error',
            'message': '요청을 확인하지 못했습니다. 입력한 메뉴를 복사해 둔 뒤 새로고침하고 다시 저장해 주세요.'
        }), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'status': 'error', 'message': '요청 형식이 올바르지 않습니다.'}), 400

    try:
        meal_date = parse_date(data.get('meal_date'))
    except (ValueError, TypeError):
        return jsonify({'status': 'error', 'message': '날짜를 확인해 주세요.'}), 400

    meal_type = data.get('meal_type')
    if meal_type not in MEAL_TYPES:
        return jsonify({'status': 'error', 'message': '식사 종류를 확인해 주세요.'}), 400

    menu = data.get('menu')
    if 'menu' not in data or not isinstance(menu, (str, type(None))):
        return jsonify({'status': 'error', 'message': '메뉴를 확인해 주세요.'}), 400

    try:
        conn = get_db_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO meals (meal_date, meal_type, menu) 
                    VALUES (%s, %s, %s)
                    ON DUPLICATE KEY UPDATE menu = %s
                """, (meal_date, meal_type, menu, menu))
            conn.commit()
        finally:
            conn.close()
    except pymysql.DataError:
        # 메뉴가 저장할 수 있는 길이를 넘은 경우
        app.logger.exception('Failed to save meal')
        return jsonify({'status': 'error', 'message': '메뉴가 너무 길어 저장할 수 없습니다.'}), 400
    except Exception:
        app.logger.exception('Failed to save meal')
        return jsonify({'status': 'error', 'message': '저장에 실패했습니다. 잠시 후 다시 시도해 주세요.'}), 500

    return jsonify({'status': 'success', 'message': '메뉴가 저장되었습니다.'})

@app.route('/api/get_meal', methods=['GET'])
def get_meal():
    if 'logged_in' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    meal_date = request.args.get('date')
    meal_type = request.args.get('type')

    if not meal_date or not meal_type:
        return jsonify({'menu': ''})

    conn = get_db_connection()
    with conn.cursor() as cursor:
        cursor.execute("SELECT menu FROM meals WHERE meal_date = %s AND meal_type = %s", (meal_date, meal_type))
        meal = cursor.fetchone()
    conn.close()

    menu_content = meal['menu'] if meal else ''
    return jsonify({'menu': menu_content})

@app.route('/api/get_menu_data')
def get_menu_data():
    today = date.today()
    view_date_str = request.args.get('view_date', today.isoformat())
    try:
        view_date = parse_date(view_date_str)
    except (ValueError, TypeError):
        view_date = today

    # PC View: Monday to Friday of the selected week
    start_of_week = view_date - timedelta(days=view_date.weekday())
    end_of_week = start_of_week + timedelta(days=4)
    
    week_dates_iso = [(start_of_week + timedelta(days=i)).isoformat() for i in range(5)]
    week_dates_obj = [(start_of_week + timedelta(days=i)) for i in range(5)]

    conn = get_db_connection()
    with conn.cursor() as cursor:
        # Fetch weekly menu for PC
        cursor.execute("SELECT * FROM meals WHERE meal_date BETWEEN %s AND %s ORDER BY meal_date, FIELD(meal_type, 'breakfast', 'lunch', 'dinner')", (start_of_week, end_of_week))
        all_meals = cursor.fetchall()

        weekly_menu = {dt: {'breakfast': '-','lunch': '-','dinner': '-'} for dt in week_dates_iso}
        for meal in all_meals:
            # Ensure meal_date is a string before using it as a key
            if isinstance(meal['meal_date'], date):
                meal_date_str_key = meal['meal_date'].isoformat()
            else:
                meal_date_str_key = meal['meal_date']
            
            if meal_date_str_key in weekly_menu:
                weekly_menu[meal_date_str_key][meal['meal_type']] = meal['menu']

        # Fetch daily menu for Mobile
        cursor.execute("SELECT * FROM meals WHERE meal_date = %s ORDER BY FIELD(meal_type, 'breakfast', 'lunch', 'dinner')", (view_date,))
        today_meals_list = cursor.fetchall()
        today_menu = {'breakfast': '-', 'lunch': '-', 'dinner': '-'}
        for meal in today_meals_list:
            today_menu[meal['meal_type']] = meal['menu']

    conn.close()
    
    # Navigation dates
    nav_dates = {
        'prev_week': (view_date - timedelta(days=7)).isoformat(),
        'next_week': (view_date + timedelta(days=7)).isoformat(),
        'prev_day': (view_date - timedelta(days=1)).isoformat(),
        'next_day': (view_date + timedelta(days=1)).isoformat(),
    }
    
    # Format week_dates for template
    week_dates_formatted = [
        {
            'iso': d.isoformat(),
            'day_name': d.strftime('%a'),
            'month': d.month,
            'day': d.day
        } for d in week_dates_obj
    ]


    return jsonify({
        'view_date': view_date.isoformat(),
        'week_dates': week_dates_formatted,
        'weekly_menu': weekly_menu,
        'today_menu': today_menu,
        'nav_dates': nav_dates,
        'view_date_formatted': {
            'year': view_date.year,
            'month': view_date.month,
            'day': view_date.day,
            'day_name': view_date.strftime('%a')
        }
    })


@app.route('/api/<string:date_str>', methods=['GET'])
def get_meals_by_date(date_str):
    try:
        meal_date = parse_date(date_str)
    except ValueError:
        return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD.'}), 400

    conn = get_db_connection()
    with conn.cursor() as cursor:
        cursor.execute("SELECT meal_type, menu FROM meals WHERE meal_date = %s", (meal_date,))
        meals = cursor.fetchall()
    conn.close()

    response = {
        'breakfast': '',
        'lunch': '',
        'dinner': ''
    }
    for meal in meals:
        meal_type = meal['meal_type']
        if meal_type in response:
            response[meal_type] = meal['menu'] if meal['menu'] is not None else ''

    return jsonify(response)


if __name__ == '__main__':
    app.run(host='0.0.0.0')