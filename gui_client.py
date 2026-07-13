"""Tkinter GUI client for the chat server. Reuses protocol.py; server.py is untouched."""
import os
import queue
import re
import socket
import threading
import time
import tkinter as tk
from tkinter import scrolledtext, simpledialog, ttk

from protocol import JSONConnection, ProtocolError
from state import role_rank

HOST = os.environ.get("SERVER_HOST", "127.0.0.1")
PORT = int(os.environ.get("SERVER_PORT", 5050))
ADDR = (HOST, PORT)

BG = "#1e1f29"
BG_PANEL = "#252631"
BG_INPUT = "#2a2b38"
FG = "#e6e6e6"
FG_DIM = "#9a9ba8"
ACCENT = "#8a8fff"
ACCENT2 = "#7ee787"
ERROR = "#ff6b6b"
SELECT_BG = "#3a3c4d"

FONT = ("Segoe UI", 10)
FONT_BOLD = ("Segoe UI", 10, "bold")

GLOBAL_LABEL = "🌐 Salon"

COMMANDS_BY_TIER = [
    ("user", "Tout le monde", [
        ("nick", "<nom>"), ("msg", "<user> <texte>"), ("time", ""), ("ping", ""),
        ("clear", ""), ("help", ""), ("quit", ""),
    ]),
    ("moderator", "Modérateur+", [
        ("kick", "<user>"), ("mute", "<user> [secondes]"), ("unmute", "<user>"),
    ]),
    ("admin", "Admin", [
        ("ban", "<user>"), ("unban", "<user>"), ("setmodo", "<user>"),
        ("remmodo", "<user>"), ("setadmin", "<user>"), ("remadmin", "<user>"),
    ]),
]


def fmt_ts(ts) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


class ColorButton(tk.Label):
    """A clickable, colored label. tk.Button ignores custom bg/fg under macOS Aqua,
    which makes text unreadable — Label honors colors on every platform."""

    def __init__(self, parent, text, command, bg=BG_PANEL, fg=FG, hover_bg=None, font=FONT, **kwargs):
        super().__init__(parent, text=text, bg=bg, fg=fg, font=font, cursor="hand2", **kwargs)
        self._bg = bg
        self._hover_bg = hover_bg or SELECT_BG
        self._command = command
        self._enabled = True
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _on_enter(self, _event):
        if self._enabled:
            self.config(bg=self._hover_bg)

    def _on_leave(self, _event):
        if self._enabled:
            self.config(bg=self._bg)

    def _on_click(self, _event):
        if self._enabled:
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.config(bg=self._bg)


class ChatApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Chat")
        self.geometry("960x600")
        self.minsize(760, 480)
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.conn = None
        self.username = None
        self.role = "user"
        self.room = "general"
        self.connected = False
        self.incoming = queue.Queue()
        self._room_names = []
        self._refresh_job = None

        self._build_login_screen()
        self.after(100, self._poll_queue)

    # ---------- login screen ----------

    def _build_login_screen(self):
        self.login_frame = tk.Frame(self, bg=BG)
        self.login_frame.place(relx=0.5, rely=0.5, anchor="center")

        tk.Label(self.login_frame, text="Rejoindre le chat", bg=BG, fg=FG,
                  font=("Segoe UI", 18, "bold")).grid(row=0, column=0, columnspan=2, pady=(0, 20))

        tk.Label(self.login_frame, text="Pseudo", bg=BG, fg=FG_DIM, font=FONT).grid(row=1, column=0, sticky="w")
        self.username_entry = tk.Entry(self.login_frame, bg=BG_INPUT, fg=FG, insertbackground=FG,
                                        relief="flat", width=30, font=FONT)
        self.username_entry.grid(row=2, column=0, columnspan=2, pady=(0, 12), ipady=5)
        self.username_entry.focus()

        tk.Label(self.login_frame, text="Mot de passe admin (optionnel)", bg=BG, fg=FG_DIM, font=FONT).grid(row=3, column=0, sticky="w")
        self.admin_pw_entry = tk.Entry(self.login_frame, bg=BG_INPUT, fg=FG, insertbackground=FG,
                                        relief="flat", width=30, show="*", font=FONT)
        self.admin_pw_entry.grid(row=4, column=0, columnspan=2, pady=(0, 12), ipady=5)

        self.login_error_label = tk.Label(self.login_frame, text="", bg=BG, fg=ERROR, wraplength=280, font=FONT)
        self.login_error_label.grid(row=5, column=0, columnspan=2, pady=(0, 8))

        self.connect_button = ColorButton(self.login_frame, "Se connecter", self._on_connect_clicked,
                                            bg=ACCENT, fg="#101018", hover_bg=ACCENT, font=FONT_BOLD,
                                            width=22, anchor="center")
        self.connect_button.grid(row=6, column=0, columnspan=2, ipady=6)

        self.username_entry.bind("<Return>", lambda e: self._on_connect_clicked())
        self.admin_pw_entry.bind("<Return>", lambda e: self._on_connect_clicked())

    def _on_connect_clicked(self):
        username = self.username_entry.get().strip()
        admin_password = self.admin_pw_entry.get() or None
        if not username:
            self.login_error_label.config(text="entre un pseudo")
            return
        self.connect_button.set_enabled(False)
        self.login_error_label.config(text="connexion…", fg=FG_DIM)
        threading.Thread(target=self._connect_and_auth, args=(username, admin_password), daemon=True).start()

    def _connect_and_auth(self, username, admin_password):
        try:
            raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            raw_sock.settimeout(5)
            raw_sock.connect(ADDR)
            raw_sock.settimeout(None)
            conn = JSONConnection(raw_sock)
            conn.send({"type": "auth", "username": username, "admin_password": admin_password})
            result = conn.receive()
        except OSError as exc:
            self.incoming.put({"type": "_auth_failed", "message": f"connexion impossible : {exc}"})
            return

        if result is None:
            self.incoming.put({"type": "_auth_failed", "message": "le serveur a fermé la connexion"})
            return
        if not result.get("ok"):
            self.incoming.put({"type": "_auth_failed", "message": result.get("message", "échec de connexion")})
            return

        self.conn = conn
        self.username = result["username"]
        self.role = result.get("role", "user")
        self.room = result.get("room", "general")
        self.incoming.put({"type": "_auth_ok"})

    # ---------- chat screen ----------

    def _build_chat_screen(self):
        self.login_frame.destroy()
        self.connected = True

        root = tk.Frame(self, bg=BG)
        root.pack(fill="both", expand=True)

        left = tk.Frame(root, bg=BG_PANEL, width=170)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        tk.Label(left, text="SALONS", bg=BG_PANEL, fg=FG_DIM, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10, pady=(10, 4))
        self.rooms_list = tk.Listbox(left, bg=BG_PANEL, fg=FG, selectbackground=SELECT_BG, relief="flat",
                                       highlightthickness=0, activestyle="none", height=6, font=FONT)
        self.rooms_list.pack(fill="x", padx=8)
        self.rooms_list.bind("<<ListboxSelect>>", self._on_room_selected)

        ColorButton(left, "+ créer un salon", self._on_create_room, bg=BG_PANEL, fg=ACCENT2,
                     hover_bg=SELECT_BG, font=FONT, anchor="w").pack(fill="x", padx=8, pady=(4, 14))

        tk.Label(left, text="UTILISATEURS", bg=BG_PANEL, fg=FG_DIM, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10, pady=(0, 4))
        self.users_list = tk.Listbox(left, bg=BG_PANEL, fg=FG, selectbackground=SELECT_BG, relief="flat",
                                       highlightthickness=0, activestyle="none", font=FONT)
        self.users_list.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        self.users_list.bind("<<ListboxSelect>>", self._on_user_selected)

        center = tk.Frame(root, bg=BG)
        center.pack(side="left", fill="both", expand=True)

        self.room_label = tk.Label(center, text=f"#{self.room}", bg=BG, fg=FG, font=("Segoe UI", 13, "bold"), anchor="w")
        self.room_label.pack(fill="x", padx=14, pady=(10, 4))

        self.log = scrolledtext.ScrolledText(center, bg=BG, fg=FG, insertbackground=FG, relief="flat",
                                               wrap="word", state="disabled", font=FONT, borderwidth=0)
        self.log.pack(fill="both", expand=True, padx=14)
        self.log.tag_config("chat", foreground=FG)
        self.log.tag_config("chat_name", foreground=ACCENT, font=FONT_BOLD)
        self.log.tag_config("private", foreground=ACCENT2)
        self.log.tag_config("system", foreground=FG_DIM)
        self.log.tag_config("error", foreground=ERROR)
        self.log.tag_config("pong", foreground=ACCENT2)

        entry_row = tk.Frame(center, bg=BG)
        entry_row.pack(fill="x", padx=14, pady=10)

        self.recipient_var = tk.StringVar(value=GLOBAL_LABEL)
        self.recipient_combo = ttk.Combobox(entry_row, textvariable=self.recipient_var, state="readonly",
                                              values=[GLOBAL_LABEL], width=13, font=FONT)
        self.recipient_combo.pack(side="left", padx=(0, 8))

        self.entry = tk.Entry(entry_row, bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat", font=FONT)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda e: self._on_send())
        self.entry.focus()

        ColorButton(entry_row, "Envoyer", self._on_send, bg=ACCENT, fg="#101018", hover_bg=ACCENT,
                     font=FONT_BOLD).pack(side="left", padx=(8, 0), ipady=6, ipadx=10)

        right = tk.Frame(root, bg=BG_PANEL, width=200)
        right.pack(side="left", fill="y")
        right.pack_propagate(False)
        tk.Label(right, text="COMMANDES", bg=BG_PANEL, fg=FG_DIM, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10, pady=(10, 4))
        self._build_commands_panel(right)

        self._append_system(f"connecté en tant que {self.username} ({self.role})")
        self._request_rooms()
        self._request_users()
        self._schedule_periodic_refresh()

    def _build_commands_panel(self, parent):
        for tier, tier_label, commands in COMMANDS_BY_TIER:
            if role_rank(self.role) < role_rank(tier):
                continue
            tk.Label(parent, text=tier_label, bg=BG_PANEL, fg=FG_DIM,
                      font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
            for name, args_hint in commands:
                label = f"/{name} {args_hint}".strip()
                ColorButton(parent, label, lambda n=name: self._prefill_command(n),
                             bg=BG_PANEL, fg=FG, hover_bg=SELECT_BG, font=FONT,
                             anchor="w").pack(fill="x", padx=6, pady=1)

    def _prefill_command(self, name):
        self.entry.delete(0, "end")
        self.entry.insert(0, f"/{name} ")
        self.entry.focus()
        self.entry.icursor("end")

    # ---------- room/user list interactions ----------

    def _on_room_selected(self, _event):
        selection = self.rooms_list.curselection()
        if not selection or selection[0] >= len(self._room_names):
            return
        room_name = self._room_names[selection[0]]
        if room_name != self.room:
            self._send_command("join", [room_name])

    def _on_user_selected(self, _event):
        selection = self.users_list.curselection()
        if not selection:
            return
        target = self.users_list.get(selection[0])
        if target == self.username:
            return
        self.recipient_var.set(target)
        self.entry.focus()

    def _on_create_room(self):
        name = simpledialog.askstring("Créer un salon", "Nom du salon :", parent=self)
        if not name:
            return
        self._send_command("create", [name])
        self.after(200, lambda: self._send_command("join", [name]))

    # ---------- sending ----------

    def _on_send(self):
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        if text.startswith("/"):
            parts = text[1:].split()
            if not parts:
                return
            cmd, args = parts[0], parts[1:]
            if cmd == "clear":
                self.log.config(state="normal")
                self.log.delete("1.0", "end")
                self.log.config(state="disabled")
                return
            if cmd == "ping":
                args = [time.time()]
            self._send_command(cmd, args)
            if cmd == "quit":
                self.after(300, self._quit_app)
            return

        recipient = self.recipient_var.get()
        if recipient == GLOBAL_LABEL:
            self._send({"type": "chat", "content": text})
        else:
            self._send_command("msg", [recipient, text])

    def _send_command(self, cmd, args):
        self._send({"type": "command", "cmd": cmd, "args": args})

    def _send(self, obj):
        if self.conn is None:
            return
        try:
            self.conn.send(obj)
        except OSError as exc:
            self._append_error(f"envoi impossible : {exc}")

    def _request_rooms(self):
        self._send_command("rooms", [])

    def _request_users(self):
        self._send_command("users", [])

    def _schedule_periodic_refresh(self):
        if not self.connected:
            return
        self._request_rooms()
        self._request_users()
        self.after(5000, self._schedule_periodic_refresh)

    def _debounced_refresh(self):
        if self._refresh_job is not None:
            self.after_cancel(self._refresh_job)
        self._refresh_job = self.after(300, self._do_debounced_refresh)

    def _do_debounced_refresh(self):
        self._refresh_job = None
        if self.connected:
            self._request_rooms()
            self._request_users()

    # ---------- receiving ----------

    def _start_receiver(self):
        threading.Thread(target=self._receiver_loop, daemon=True).start()

    def _receiver_loop(self):
        while True:
            try:
                msg = self.conn.receive()
            except ProtocolError as exc:
                self.incoming.put({"type": "error", "content": f"erreur de protocole : {exc}"})
                continue
            except OSError:
                self.incoming.put({"type": "_disconnected"})
                return
            if msg is None:
                self.incoming.put({"type": "_disconnected"})
                return
            self.incoming.put(msg)

    def _poll_queue(self):
        try:
            while True:
                msg = self.incoming.get_nowait()
                self._handle_message(msg)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _handle_message(self, msg):
        msg_type = msg.get("type")

        if msg_type == "_auth_failed":
            self.connect_button.set_enabled(True)
            self.login_error_label.config(text=msg["message"], fg=ERROR)
            return
        if msg_type == "_auth_ok":
            self._build_chat_screen()
            self._start_receiver()
            return
        if msg_type == "_disconnected":
            self._append_system("déconnecté du serveur")
            if self.conn is not None:
                try:
                    self.conn.close()
                except OSError:
                    pass
                self.conn = None
            self._disable_chat()
            return

        if msg_type == "chat":
            self._append(f"[{fmt_ts(msg['ts'])}] #{msg['room']} ", "system")
            self._append(f"{msg['from']}: ", "chat_name")
            self._append(f"{msg['content']}\n", "chat")
        elif msg_type == "private":
            self._append(f"[{fmt_ts(msg['ts'])}] (privé) {msg['from']}: {msg['content']}\n", "private")
        elif msg_type == "private_sent":
            self._append(f"[{fmt_ts(msg['ts'])}] (privé -> {msg['to']}) : {msg['content']}\n", "private")
        elif msg_type == "system":
            self._handle_system(msg["content"])
        elif msg_type == "error":
            self._append(f"[erreur] {msg['content']}\n", "error")
        elif msg_type == "pong":
            rtt_ms = (time.time() - msg["ts"]) * 1000
            self._append(f"[pong] aller-retour : {rtt_ms:.1f} ms\n", "pong")
        else:
            self._append(f"[?] {msg}\n", "system")

    def _handle_system(self, content):
        if content.startswith("rooms: "):
            self._update_rooms_list(content)
            return
        if content.startswith("users in '"):
            self._update_users_list(content)
            return

        self._append(f"[système] {content}\n", "system")
        self._sync_room_from_system(content)
        self._debounced_refresh()

    def _sync_room_from_system(self, content):
        m = re.match(r"^joined room '(.+)'$", content) or re.match(r"^back in '(.+)'$", content)
        if m:
            self.room = m.group(1)
            self.room_label.config(text=f"#{self.room}")

    def _update_rooms_list(self, content):
        body = content[len("rooms: "):]
        entries = re.findall(r"(\S+) \((\d+)\)", body)
        self._room_names = [name for name, _ in entries]
        self.rooms_list.delete(0, "end")
        for name, count in entries:
            marker = "➤ " if name == self.room else "   "
            self.rooms_list.insert("end", f"{marker}{name} ({count})")

    def _update_users_list(self, content):
        after_colon = content.split(":", 1)[1].strip() if ":" in content else ""
        names = [n.strip() for n in after_colon.split(",") if n.strip()]
        self.users_list.delete(0, "end")
        for name in names:
            self.users_list.insert("end", name)

        others = [n for n in names if n != self.username]
        values = [GLOBAL_LABEL] + others
        self.recipient_combo.config(values=values)
        if self.recipient_var.get() not in values:
            self.recipient_var.set(GLOBAL_LABEL)

    def _append(self, text, tag=None):
        self.log.config(state="normal")
        self.log.insert("end", text, tag or ())
        self.log.see("end")
        self.log.config(state="disabled")

    def _append_system(self, text):
        self._append(f"[système] {text}\n", "system")

    def _append_error(self, text):
        self._append(f"[erreur] {text}\n", "error")

    def _disable_chat(self):
        self.connected = False
        self.entry.config(state="disabled")

    def _quit_app(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
            self.conn = None
        self.destroy()

    def on_close(self):
        self.connected = False
        if self.conn is not None:
            try:
                self.conn.send({"type": "command", "cmd": "quit", "args": []})
            except OSError:
                pass
            try:
                self.conn.close()
            except OSError:
                pass
        self.destroy()


def main():
    app = ChatApp()
    app.mainloop()


if __name__ == "__main__":
    main()
