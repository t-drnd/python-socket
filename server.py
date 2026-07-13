import os
import socket
import threading
import time
from collections import deque

from dotenv import load_dotenv

import commands
from protocol import JSONConnection, ProtocolError
from state import DEFAULT_ROOM, SharedState, ClientSession, validate_username

load_dotenv()

HOST = os.environ.get("SERVER_HOST", "0.0.0.0")
PORT = int(os.environ.get("SERVER_PORT", 5050))
ADDR = (HOST, PORT)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")

IDLE_TIMEOUT_SECONDS = 300
REAPER_INTERVAL_SECONDS = 15
MAX_AUTH_ATTEMPTS = 5
RATE_LIMIT_MAX_MESSAGES = 10
RATE_LIMIT_WINDOW_SECONDS = 5
RATE_LIMIT_MAX_VIOLATIONS = 5

state = SharedState()


class ServerContext:
    """Passed to command handlers; lets them force-disconnect a session."""

    def __init__(self, shared_state: SharedState):
        self.state = shared_state

    def disconnect(self, username: str) -> None:
        session = self.state.get(username)
        if session is None:
            return
        try:
            session.conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        session.conn.close()


ctx = ServerContext(state)


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}")


def authenticate(conn: JSONConnection, addr) -> ClientSession:
    """Runs the username handshake (no password). Returns a ClientSession or raises ProtocolError/EOFError."""
    attempts = 0
    while attempts < MAX_AUTH_ATTEMPTS:
        msg = conn.receive()
        if msg is None:
            raise EOFError("client disconnected during auth")
        if not isinstance(msg, dict) or msg.get("type") != "auth":
            conn.send({"type": "auth_result", "ok": False, "message": "expected an auth message first"})
            attempts += 1
            continue

        username = msg.get("username")
        admin_password = msg.get("admin_password")

        try:
            validate_username(username)
            if state.is_banned(username):
                raise ValueError("this username is banned")
            if state.is_online(username):
                raise ValueError("this username is already connected")
        except ValueError as exc:
            conn.send({"type": "auth_result", "ok": False, "message": str(exc)})
            attempts += 1
            continue

        role = state.get_role(username)
        if admin_password and ADMIN_PASSWORD and admin_password == ADMIN_PASSWORD:
            role = "admin"
        state.set_role(username, role)

        conn.send({
            "type": "auth_result", "ok": True,
            "message": f"welcome, {username}!",
            "username": username, "role": role, "room": DEFAULT_ROOM,
        })
        return ClientSession(conn, addr, username, role)

    raise ProtocolError("too many failed auth attempts")


def check_rate_limit(violation_state: dict, timestamps: deque) -> bool:
    """Returns True if the message should be dropped for flooding."""
    now = time.time()
    timestamps.append(now)
    while timestamps and now - timestamps[0] > RATE_LIMIT_WINDOW_SECONDS:
        timestamps.popleft()
    if len(timestamps) > RATE_LIMIT_MAX_MESSAGES:
        violation_state["count"] += 1
        return True
    return False


def handle_client(conn: JSONConnection, addr) -> None:
    session = None
    try:
        session = authenticate(conn, addr)
    except (EOFError, ProtocolError, OSError) as exc:
        log(f"[{addr}] auth failed/aborted: {exc}")
        conn.close()
        return

    state.add_session(session)
    log(f"[{addr}] {session.username} logged in as {session.role}")
    state.broadcast(DEFAULT_ROOM, {"type": "system", "content": f"{session.username} joined {DEFAULT_ROOM}"}, exclude=session.username)

    timestamps: deque = deque()
    violation_state = {"count": 0}

    try:
        while True:
            try:
                msg = conn.receive()
            except ProtocolError as exc:
                session.send({"type": "error", "content": f"protocol error: {exc}"})
                continue

            if msg is None:
                break
            if not isinstance(msg, dict):
                session.send({"type": "error", "content": "expected a JSON object"})
                continue

            session.touch()

            if check_rate_limit(violation_state, timestamps):
                session.send({"type": "error", "content": "you're sending messages too fast, slow down"})
                if violation_state["count"] >= RATE_LIMIT_MAX_VIOLATIONS:
                    session.send({"type": "system", "content": "disconnected for repeated flooding"})
                    break
                continue

            msg_type = msg.get("type")
            try:
                if msg_type == "chat":
                    commands.handle_chat(ctx, session, msg.get("content"))
                elif msg_type == "command":
                    cmd = msg.get("cmd")
                    args = msg.get("args") or []
                    if cmd == "quit":
                        session.send({"type": "system", "content": "goodbye"})
                        break
                    commands.handle_command(ctx, session, cmd, args)
                else:
                    session.send({"type": "error", "content": f"unknown message type '{msg_type}'"})
            except commands.CommandError as exc:
                session.send({"type": "error", "content": str(exc)})

    except (ConnectionError, OSError) as exc:
        log(f"[{addr}] {session.username} connection error: {exc}")
    finally:
        state.remove_session(session.username)
        state.broadcast(session.room, {"type": "system", "content": f"{session.username} disconnected"})
        conn.close()
        log(f"[{addr}] {session.username} disconnected")


def reaper_loop() -> None:
    while True:
        time.sleep(REAPER_INTERVAL_SECONDS)
        now = time.time()
        with state.lock:
            idle = [s for s in state.sessions.values() if now - s.last_active > IDLE_TIMEOUT_SECONDS]
        for session in idle:
            log(f"disconnecting {session.username}: idle timeout")
            try:
                session.send({"type": "system", "content": "disconnected: idle timeout"})
            except OSError:
                pass
            ctx.disconnect(session.username)


def main() -> None:
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind(ADDR)
    server_sock.listen(5)
    log(f"listening on {ADDR}")

    threading.Thread(target=reaper_loop, daemon=True).start()

    try:
        while True:
            try:
                raw_conn, addr = server_sock.accept()
            except OSError as exc:
                log(f"accept() failed: {exc}")
                continue
            conn = JSONConnection(raw_conn)
            threading.Thread(target=handle_client, args=(conn, addr), daemon=True).start()
    except KeyboardInterrupt:
        log("shutting down")
    finally:
        server_sock.close()


if __name__ == "__main__":
    main()
