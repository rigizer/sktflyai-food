"""로그인 실패 횟수 제한. 기록을 DB에 두어 워커끼리 공유하고 재시작해도 유지한다."""
import ipaddress
import math

WINDOW_SECONDS = 15 * 60
CLIENT_LIMIT = 10  # 접속자 한 명 또는 로그인한 적 있는 기기 하나
PEER_LIMIT = 50    # 같은 주소에서 직접 연결된 접속자 전체


def create_table(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS login_failures (
            bucket VARCHAR(100) PRIMARY KEY,
            failures INT NOT NULL,
            expires_at DATETIME NOT NULL
        )
    """)


def _network(address):
    try:
        ip = ipaddress.ip_address((address or '').strip())
    except ValueError:
        return 'unknown'
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        # IPv6는 한 사람이 /64 대역을 통째로 쓰므로 대역 단위로 센다.
        return str(ipaddress.ip_network((int(ip), 64), strict=False))
    return str(ip)


def get_buckets(peer, forwarded_for, device_id):
    """이번 시도를 셀 (기록 이름, 한도) 목록을 돌려준다."""
    if device_id:
        # 로그인한 적 있는 기기는 따로 세어, 다른 사람의 실패 때문에 막히지 않게 한다.
        return [(f'device:{device_id}', CLIENT_LIMIT)]
    peer = _network(peer)
    # 프록시가 덧붙인 마지막 값만 쓴다. 직접 접속하면 이 값도 꾸밀 수 있으므로
    # 꾸밀 수 없는 연결 주소 기준의 전체 한도를 함께 적용한다.
    client = _network(forwarded_for.rsplit(',', 1)[-1]) if forwarded_for else peer
    return [(f'client:{peer}:{client}', CLIENT_LIMIT), (f'peer:{peer}', PEER_LIMIT)]


def _lock(conn, cursor):
    # 동시에 들어온 시도가 한도를 넘겨 통과하지 않도록 한 번에 하나씩 센다.
    cursor.execute("SELECT GET_LOCK('sktflyai_food_login', 10) AS locked")
    if cursor.fetchone()['locked'] != 1:
        raise RuntimeError('Could not acquire the login lock.')
    # 앞서 시작한 읽기를 끝내야 그사이 다른 워커가 바꾼 기록과 충돌하지 않는다.
    conn.rollback()


def _unlock(cursor):
    cursor.execute("SELECT RELEASE_LOCK('sktflyai_food_login')")


def reserve_attempt(conn, buckets):
    """비밀번호를 확인하기 전에 실패로 먼저 세고 0을, 한도를 넘었으면 남은 초를 돌려준다."""
    with conn.cursor() as cursor:
        _lock(conn, cursor)
        cursor.execute("DELETE FROM login_failures WHERE expires_at <= UTC_TIMESTAMP()")
        wait = 0
        for bucket, limit in buckets:
            cursor.execute("""
                SELECT TIMESTAMPDIFF(SECOND, UTC_TIMESTAMP(), expires_at) AS wait
                FROM login_failures WHERE bucket = %s AND failures >= %s
            """, (bucket, limit))
            row = cursor.fetchone()
            if row:
                wait = max(wait, row['wait'], 1)
        # 막힌 시도는 세지 않는다. 계속 시도해도 제한 시간이 늘어나지 않는다.
        if not wait:
            for bucket, _ in buckets:
                cursor.execute("""
                    INSERT INTO login_failures (bucket, failures, expires_at)
                    VALUES (%s, 1, UTC_TIMESTAMP() + INTERVAL %s SECOND)
                    ON DUPLICATE KEY UPDATE failures = failures + 1
                """, (bucket, WINDOW_SECONDS))
        conn.commit()
        _unlock(cursor)
    return wait


def clear_failures(conn, buckets):
    """로그인에 성공한 접속자의 기록을 지우고, 전체 기록에서는 이번 시도만 뺀다."""
    with conn.cursor() as cursor:
        _lock(conn, cursor)
        cursor.execute("DELETE FROM login_failures WHERE bucket = %s", (buckets[0][0],))
        for bucket, _ in buckets[1:]:
            cursor.execute("UPDATE login_failures SET failures = failures - 1 WHERE bucket = %s AND failures > 0",
                           (bucket,))
        conn.commit()
        _unlock(cursor)


def wait_message(seconds):
    return f'로그인 시도가 너무 많습니다. {math.ceil(seconds / 60)}분 뒤에 다시 시도해 주세요.'
