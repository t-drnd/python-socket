import getpass
import os
import socket
import sys
import threading
import time

from protocol import JSONConnection, ProtocolError

HOST = os.environ.get("SERVER_HOST", "127.0.0.1")
PORT = int(os.environ.get("SERVER_PORT", 5050))
ADDR = (HOST, PORT)


def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def fmt_ts(ts) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def receiver_loop(conn: JSONConnection) -> None:
    while True:
        try:
            msg = conn.receive()
        except ProtocolError as exc:
            print(f"\n[protocol error] {exc}")
            continue
        except OSError:
            break

        if msg is None:
            print("\n[disconnected from server]")
            os._exit(0)

        msg_type = msg.get("type")
        if msg_type == "chat":
            print(f"\n[{fmt_ts(msg['ts'])}] #{msg['room']} {msg['from']}: {msg['content']}")
        elif msg_type == "private":
            print(f"\n[{fmt_ts(msg['ts'])}] (private) {msg['from']}: {msg['content']}")
        elif msg_type == "private_sent":
            print(f"\n[{fmt_ts(msg['ts'])}] (private -> {msg['to']}): {msg['content']}")
        elif msg_type == "system":
            print(f"\n[system] {msg['content']}")
        elif msg_type == "error":
            print(f"\n[error] {msg['content']}")
        elif msg_type == "pong":
            rtt_ms = (time.time() - msg["ts"]) * 1000
            print(f"\n[pong] round-trip: {rtt_ms:.1f} ms")
        else:
            print(f"\n[?] {msg}")
        print("> ", end="", flush=True)


def do_auth(conn: JSONConnection) -> str:
    while True:
        username = input("Username: ").strip()
        admin_password = getpass.getpass("Admin password (leave blank if you're not an admin): ")
        conn.send({"type": "auth", "username": username, "admin_password": admin_password or None})
        result = conn.receive()
        if result is None:
            print("server closed the connection")
            sys.exit(1)
        if result.get("ok"):
            print(result.get("message"))
            return result["username"]
        print(f"failed: {result.get('message')}")


def main() -> None:
    raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw_sock.connect(ADDR)
    conn = JSONConnection(raw_sock)

    do_auth(conn)

    threading.Thread(target=receiver_loop, args=(conn,), daemon=True).start()

    print("connected. Type /help for commands.")
    try:
        while True:
            line = input("> ")
            if not line:
                continue
            if line.startswith("/"):
                parts = line[1:].split()
                cmd, args = parts[0], parts[1:]
                if cmd == "clear":
                    clear_screen()
                    continue
                if cmd == "ping":
                    args = [time.time()]
                conn.send({"type": "command", "cmd": cmd, "args": args})
                if cmd == "quit":
                    time.sleep(0.2)
                    break
            else:
                conn.send({"type": "chat", "content": line})
    except (EOFError, KeyboardInterrupt):
        try:
            conn.send({"type": "command", "cmd": "quit", "args": []})
        except OSError:
            pass
    finally:
        conn.close()


if __name__ == "__main__":
    main()
