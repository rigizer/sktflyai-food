import socket
import struct

# 요청을 보내지 않는 연결 하나 때문에 다른 접속자가 기다리지 않도록 스레드를 쓴다.
# 요청마다 DB에 연결하므로 DB 연결도 이 수를 넘지 않는다.
threads = 8

# 요청을 보내다 멈춘 연결이 스레드를 계속 차지하지 않도록 끊는 시간(초)
SOCKET_TIMEOUT = 10


def when_ready(server):
    # 접속마다 만들어지는 소켓이 이 설정을 물려받는다.
    timeout = struct.pack('ll', SOCKET_TIMEOUT, 0)
    for listener in server.LISTENERS:
        listener.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, timeout)
        listener.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, timeout)
