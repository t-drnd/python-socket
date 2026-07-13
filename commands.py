"""Command dispatch and role permission checks for the chat server."""
import time

from state import DEFAULT_ROOM, ROLES, role_rank, validate_username

MAX_CONTENT_LEN = 2000
ROOM_NAME_RE_MSG = "room names must be 1-30 chars: letters, digits, underscore, dash"


class CommandError(Exception):
    """User-facing error; sent back to the invoking client only."""


def _require_role(session, min_role: str) -> None:
    if role_rank(session.role) < role_rank(min_role):
        raise CommandError(f"you need at least the '{min_role}' role to do that")


def _require_online_target(state, username: str):
    target = state.get(username)
    if target is None:
        raise CommandError(f"'{username}' is not online")
    return target


def _require_lower_rank(session, target) -> None:
    if target.username == session.username:
        raise CommandError("you can't target yourself")
    if role_rank(target.role) >= role_rank(session.role):
        raise CommandError(f"'{target.username}' outranks or equals you, you can't do that")


def _clean_content(content) -> str:
    if not isinstance(content, str) or not content.strip():
        raise CommandError("message content can't be empty")
    if len(content) > MAX_CONTENT_LEN:
        raise CommandError(f"message too long (max {MAX_CONTENT_LEN} chars)")
    return "".join(ch for ch in content if ch == "\n" or ord(ch) >= 32)


def cmd_nick(ctx, session, args):
    if len(args) != 1:
        raise CommandError("usage: /nick <new_name>")
    new_name = args[0]
    old_name = session.username
    try:
        validate_username(new_name)
    except ValueError as exc:
        raise CommandError(str(exc))
    if ctx.state.is_online(new_name):
        raise CommandError("username already taken")
    ctx.state.rename_session(old_name, new_name)
    session.send({"type": "system", "content": f"your nickname is now '{new_name}'"})
    ctx.state.broadcast(session.room, {"type": "system", "content": f"{old_name} is now known as {new_name}"}, exclude=new_name)


def cmd_msg(ctx, session, args):
    if len(args) < 2:
        raise CommandError("usage: /msg <user> <text>")
    target_name, text = args[0], " ".join(args[1:])
    text = _clean_content(text)
    target = _require_online_target(ctx.state, target_name)
    target.send({"type": "private", "from": session.username, "content": text, "ts": time.time()})
    session.send({"type": "private_sent", "to": target_name, "content": text, "ts": time.time()})


def cmd_time(ctx, session, args):
    session.send({"type": "system", "content": f"server time: {time.strftime('%Y-%m-%d %H:%M:%S')}"})


def cmd_ping(ctx, session, args):
    client_ts = args[0] if args else time.time()
    session.send({"type": "pong", "ts": client_ts})


def cmd_rooms(ctx, session, args):
    rooms = ctx.state.list_rooms()
    listing = ", ".join(f"{name} ({count})" for name, count in sorted(rooms.items()))
    session.send({"type": "system", "content": f"rooms: {listing}"})


def cmd_users(ctx, session, args):
    members = ctx.state.room_members(session.room)
    session.send({"type": "system", "content": f"users in '{session.room}': {', '.join(sorted(members))}"})


def cmd_create(ctx, session, args):
    if len(args) != 1:
        raise CommandError("usage: /create <room>")
    room = args[0]
    if not room or len(room) > 30:
        raise CommandError(ROOM_NAME_RE_MSG)
    if not ctx.state.create_room(room):
        raise CommandError(f"room '{room}' already exists")
    session.send({"type": "system", "content": f"room '{room}' created"})


def cmd_join(ctx, session, args):
    if len(args) != 1:
        raise CommandError("usage: /join <room>")
    room = args[0]
    if room not in ctx.state.list_rooms():
        raise CommandError(f"room '{room}' does not exist, use /create first")
    old_room = session.room
    ctx.state.broadcast(old_room, {"type": "system", "content": f"{session.username} left {old_room}"}, exclude=session.username)
    ctx.state.move_room(session.username, room)
    session.send({"type": "system", "content": f"joined room '{room}'"})
    ctx.state.broadcast(room, {"type": "system", "content": f"{session.username} joined {room}"}, exclude=session.username)


def cmd_leave(ctx, session, args):
    if session.room == DEFAULT_ROOM:
        raise CommandError(f"you're already in the default room '{DEFAULT_ROOM}'")
    old_room = session.room
    ctx.state.broadcast(old_room, {"type": "system", "content": f"{session.username} left {old_room}"}, exclude=session.username)
    ctx.state.move_room(session.username, DEFAULT_ROOM)
    session.send({"type": "system", "content": f"back in '{DEFAULT_ROOM}'"})
    ctx.state.broadcast(DEFAULT_ROOM, {"type": "system", "content": f"{session.username} joined {DEFAULT_ROOM}"}, exclude=session.username)


def cmd_kick(ctx, session, args):
    _require_role(session, "moderator")
    if len(args) != 1:
        raise CommandError("usage: /kick <user>")
    target = _require_online_target(ctx.state, args[0])
    _require_lower_rank(session, target)
    target.send({"type": "system", "content": f"you were kicked by {session.username}"})
    ctx.disconnect(target.username)
    ctx.state.broadcast(target.room, {"type": "system", "content": f"{target.username} was kicked by {session.username}"})


def cmd_mute(ctx, session, args):
    _require_role(session, "moderator")
    if len(args) < 1:
        raise CommandError("usage: /mute <user> [seconds]")
    target = _require_online_target(ctx.state, args[0])
    _require_lower_rank(session, target)
    duration = None
    if len(args) > 1:
        try:
            duration = float(args[1])
        except ValueError:
            raise CommandError("duration must be a number of seconds")
    target.mute_until = (time.time() + duration) if duration else float("inf")
    target.send({"type": "system", "content": f"you were muted by {session.username}" + (f" for {duration:.0f}s" if duration else "")})
    session.send({"type": "system", "content": f"{target.username} muted"})


def cmd_unmute(ctx, session, args):
    _require_role(session, "moderator")
    if len(args) != 1:
        raise CommandError("usage: /unmute <user>")
    target = _require_online_target(ctx.state, args[0])
    target.mute_until = None
    target.send({"type": "system", "content": f"you were unmuted by {session.username}"})
    session.send({"type": "system", "content": f"{target.username} unmuted"})


def cmd_ban(ctx, session, args):
    _require_role(session, "admin")
    if len(args) != 1:
        raise CommandError("usage: /ban <user>")
    username = args[0]
    if username == session.username:
        raise CommandError("you can't target yourself")
    if role_rank(ctx.state.get_role(username)) >= role_rank(session.role):
        raise CommandError(f"'{username}' outranks or equals you, you can't do that")
    ctx.state.set_banned(username, True)
    target = ctx.state.get(username)
    if target is not None:
        target.send({"type": "system", "content": f"you were banned by {session.username}"})
        ctx.disconnect(username)
    session.send({"type": "system", "content": f"{username} banned"})


def cmd_unban(ctx, session, args):
    _require_role(session, "admin")
    if len(args) != 1:
        raise CommandError("usage: /unban <user>")
    username = args[0]
    ctx.state.set_banned(username, False)
    session.send({"type": "system", "content": f"{username} unbanned"})


def _set_role_cmd(ctx, session, args, new_role):
    _require_role(session, "admin")
    if len(args) != 1:
        raise CommandError(f"usage: /{'set' if new_role != 'user' else 'rem'}... <user>")
    username = args[0]
    if username == session.username:
        raise CommandError("you can't change your own role")
    ctx.state.set_role(username, new_role)
    target = ctx.state.get(username)
    if target is not None:
        target.send({"type": "system", "content": f"your role is now '{new_role}' (set by {session.username})"})
    session.send({"type": "system", "content": f"{username}'s role is now '{new_role}'"})


def cmd_setmodo(ctx, session, args):
    _set_role_cmd(ctx, session, args, "moderator")


def cmd_remmodo(ctx, session, args):
    _set_role_cmd(ctx, session, args, "user")


def cmd_setadmin(ctx, session, args):
    _set_role_cmd(ctx, session, args, "admin")


def cmd_remadmin(ctx, session, args):
    _set_role_cmd(ctx, session, args, "user")


HELP_TEXT = """available commands:
  /nick <name>              change your nickname
  /msg <user> <text>        send a private message
  /time                     show server time
  /ping                     measure round-trip latency
  /clear                    clear your terminal (client-side)
  /rooms                    list rooms
  /users                    list users in your current room
  /create <room>            create a room
  /join <room>              join a room
  /leave                    return to the default room
  /help                     show this help
  /quit                     disconnect
moderator+:
  /kick <user>              disconnect a user
  /mute <user> [seconds]    prevent a user from chatting
  /unmute <user>
admin+:
  /ban <user> / /unban <user>
  /setmodo <user> / /remmodo <user>
  /setadmin <user> / /remadmin <user>"""


def cmd_help(ctx, session, args):
    session.send({"type": "system", "content": HELP_TEXT})


DISPATCH = {
    "nick": cmd_nick,
    "msg": cmd_msg,
    "time": cmd_time,
    "ping": cmd_ping,
    "rooms": cmd_rooms,
    "users": cmd_users,
    "create": cmd_create,
    "join": cmd_join,
    "leave": cmd_leave,
    "kick": cmd_kick,
    "mute": cmd_mute,
    "unmute": cmd_unmute,
    "ban": cmd_ban,
    "unban": cmd_unban,
    "setmodo": cmd_setmodo,
    "remmodo": cmd_remmodo,
    "setadmin": cmd_setadmin,
    "remadmin": cmd_remadmin,
    "help": cmd_help,
}


def handle_command(ctx, session, cmd: str, args: list):
    handler = DISPATCH.get(cmd)
    if handler is None:
        raise CommandError(f"unknown command '/{cmd}', try /help")
    handler(ctx, session, args)


def handle_chat(ctx, session, content):
    if session.is_muted():
        raise CommandError("you are muted")
    content = _clean_content(content)
    ctx.state.broadcast(
        session.room,
        {"type": "chat", "from": session.username, "room": session.room, "content": content, "ts": time.time()},
    )
