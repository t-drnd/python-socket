"""In-memory server state: connected sessions, rooms, roles."""
import re
import threading
import time

from protocol import JSONConnection

ROLES = ("user", "moderator", "admin")
DEFAULT_ROOM = "general"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")


def role_rank(role: str) -> int:
    return ROLES.index(role)


def validate_username(username: str) -> None:
    if not USERNAME_RE.match(username or ""):
        raise ValueError("username must be 3-20 chars: letters, digits, underscore")


class ClientSession:
    def __init__(self, conn: JSONConnection, addr, username: str, role: str):
        self.conn = conn
        self.addr = addr
        self.username = username
        self.role = role
        self.room = DEFAULT_ROOM
        self.last_active = time.time()
        self.mute_until = None  # None, a unix timestamp, or float("inf")
        self._send_lock = threading.Lock()

    def send(self, obj: dict) -> None:
        with self._send_lock:
            self.conn.send(obj)

    def touch(self) -> None:
        self.last_active = time.time()

    def is_muted(self) -> bool:
        if self.mute_until is None:
            return False
        if self.mute_until == float("inf"):
            return True
        return time.time() < self.mute_until


class SharedState:
    def __init__(self):
        self.lock = threading.RLock()
        self.sessions: dict[str, ClientSession] = {}
        self.rooms: dict[str, set] = {DEFAULT_ROOM: set()}
        self.roles: dict[str, str] = {}  # username -> role, sticky for the server's uptime
        self.banned: set = set()

    def add_session(self, session: ClientSession) -> None:
        with self.lock:
            self.sessions[session.username] = session
            self.rooms.setdefault(session.room, set()).add(session.username)

    def remove_session(self, username: str):
        with self.lock:
            session = self.sessions.pop(username, None)
            if session is not None:
                members = self.rooms.get(session.room)
                if members is not None:
                    members.discard(username)
                    if not members and session.room != DEFAULT_ROOM:
                        del self.rooms[session.room]
            return session

    def get(self, username: str):
        with self.lock:
            return self.sessions.get(username)

    def is_online(self, username: str) -> bool:
        with self.lock:
            return username in self.sessions

    def room_members(self, room: str):
        with self.lock:
            return list(self.rooms.get(room, ()))

    def list_rooms(self):
        with self.lock:
            return {name: len(members) for name, members in self.rooms.items()}

    def create_room(self, room: str) -> bool:
        with self.lock:
            if room in self.rooms:
                return False
            self.rooms[room] = set()
            return True

    def move_room(self, username: str, new_room: str) -> None:
        with self.lock:
            session = self.sessions[username]
            old_room = session.room
            old_members = self.rooms.get(old_room)
            if old_members is not None:
                old_members.discard(username)
                if not old_members and old_room != DEFAULT_ROOM:
                    del self.rooms[old_room]
            self.rooms.setdefault(new_room, set()).add(username)
            session.room = new_room

    def rename_session(self, old_username: str, new_username: str) -> None:
        with self.lock:
            session = self.sessions.pop(old_username)
            session.username = new_username
            self.sessions[new_username] = session
            members = self.rooms.get(session.room)
            if members is not None:
                members.discard(old_username)
                members.add(new_username)
            if old_username in self.roles:
                self.roles[new_username] = self.roles.pop(old_username)
            if old_username in self.banned:
                self.banned.discard(old_username)
                self.banned.add(new_username)

    def get_role(self, username: str) -> str:
        with self.lock:
            return self.roles.get(username, "user")

    def set_role(self, username: str, role: str) -> None:
        with self.lock:
            self.roles[username] = role
            session = self.sessions.get(username)
            if session is not None:
                session.role = role

    def is_banned(self, username: str) -> bool:
        with self.lock:
            return username in self.banned

    def set_banned(self, username: str, banned: bool) -> None:
        with self.lock:
            if banned:
                self.banned.add(username)
            else:
                self.banned.discard(username)

    def broadcast(self, room: str, obj: dict, exclude: str = None) -> None:
        for username in self.room_members(room):
            if username == exclude:
                continue
            session = self.get(username)
            if session is not None:
                try:
                    session.send(obj)
                except OSError:
                    pass
