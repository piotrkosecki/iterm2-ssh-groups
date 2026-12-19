"""SSHGroups – automatic, per-window iTerm2 groups for local and nested SSH.

This script uses iTerm2 metadata only. It doesn't start SSH, inject input, read
the screen, parse keys, or change any local or remote shell configuration.
"""
from __future__ import annotations

import asyncio
import fcntl
import ipaddress
import json
import os
import re
import shlex
import socket
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import iterm2
from iterm2 import notifications, rpc

LOCAL = "local"
CACHE = Path.home() / "Library/Application Support/iTerm2/SSHGroups/aliases.json"
SESSION_ROUTE = "user.sshGroupsRoute"
HOST = re.compile(r"[\w][\w.-]{0,252}")
PROMPT = re.compile(r"^[^\s@:]{1,120}@(\[[0-9a-fA-F:%.]+\]|[\w.-]+)(?::|\s[-–—]\s|$)")
SSH = re.compile(r"^(?:(?:command|exec)\s+)?(?:\S*/)?(?:ssh|it2ssh)(?:\s|$)")
WATCH = ("jobName", "terminalWindowName", "hostname", "sshIntegrationLevel",
         "terminalIconName", "jobPid")


def host(value):
    """Only keep validated host labels, never users, paths or arbitrary text."""
    if not isinstance(value, str):
        return ""
    value = value.strip().rstrip(".").lower()
    if HOST.fullmatch(value):
        return value
    if ":" in value and len(value) <= 64:
        try:
            return str(ipaddress.IPv6Address(value.strip("[]").split("%", 1)[0]))
        except ValueError:
            pass
    return ""


def short(value):
    return value if ":" in value or re.fullmatch(r"[0-9.]+", value) else value.split(".", 1)[0]


def prompt_host(title):
    match = PROMPT.match((title or "").strip())
    return host(match[1]) if match else ""


def target(word):
    word = word.removeprefix("ssh://").rsplit("@", 1)[-1]
    if word.startswith("["):
        return host(word.partition("]")[0] + "]")
    if word.count(":") == 1 and word.partition(":")[2].isdigit():
        word = word.partition(":")[0]
    return host(word)


def destination(line):
    """Read the actual destination of ssh, ignoring flags, proxies and commands."""
    if not isinstance(line, str) or len(line) > 8192:
        return ""
    line = line.strip()
    if not SSH.match(line):
        return ""
    try:
        words = shlex.split(line)
    except ValueError:
        return ""
    if words and words[0] in ("command", "exec"):
        words.pop(0)
    if not words or words.pop(0).rsplit("/", 1)[-1] not in ("ssh", "it2ssh"):
        return ""
    args = iter(words)
    for word in args:
        if word == "--":
            word = next(args, "")
        elif word.startswith("-"):
            for i, flag in enumerate(word[1:], 2):
                if flag in "BbcDEeFIiJLlmOoPpQRSWw":
                    if len(word) == i:
                        next(args, None)
                    break
            continue
        return target(word)
    return ""


class AliasBook:
    """Learn only observed SSH destination/host pairs. Never run shell commands.

    The origin is (reported host, chosen alias), or ("", "") for the Mac.
    Preserve conflicting observations instead of guessing when several match.
    """
    def __init__(self, path=None):
        self.path = path
        self.entries = {}
        if path is None or not path.is_file():
            return
        try:
            if path.stat().st_size > 2_000_000:
                raise ValueError()
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                raise ValueError()
            for row in data["bindings"][-1024:]:
                via, via_alias, name, alias = row
                if ((not via and not via_alias) or (host(via) and host(via_alias))) and host(name) and host(alias):
                    self.entries[(host(via), host(via_alias), host(name), host(alias))] = None
        except (OSError, KeyError, TypeError, ValueError):
            # A damaged or newer file must not break grouping or be overwritten.
            print("SSHGroups: alias cache unreadable, using memory only.", flush=True)
            self.path = None

    def remember(self, origin, name, alias):
        key = (*origin, name, alias)
        if not name or not alias or key in self.entries:
            return
        self.entries[key] = None
        if len(self.entries) > 1024:
            self.entries.pop(next(iter(self.entries)))
        if self.path is None:
            return
        temp = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=self.path.parent, delete=False) as f:
                temp = Path(f.name)
                json.dump({"version": 1, "bindings": list(self.entries)}, f, indent=2)
                f.write("\n")
            os.replace(temp, self.path)
        except OSError:
            print("SSHGroups: cannot save aliases, using memory only.", flush=True)
            self.path = None
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass

    def lookup(self, origin, name):
        matches = {alias for via, via_alias, label, alias in self.entries
                   if (via, via_alias) == origin and label == name}
        if not matches:
            matches = {alias for _, _, label, alias in self.entries if label == name}
        return next(iter(matches)) if len(matches) == 1 else ""


@dataclass
class SessionState:
    book: AliasBook = field(default_factory=AliasBook)
    route: list = field(default_factory=list)
    pending: str = ""
    deadline: float = 0
    wants_icon: bool = False
    remote: bool = False
    pid: int = 0
    previous_title_host: str = ""
    reported_host: str = ""
    last_saved: str = ""
    early: list = field(default_factory=list)

    def title_event(self, title):
        line = (title or "").strip()
        if SSH.match(line):
            self.pending = destination(line)
            # Some shells truncate the long title but send the alias in OSC 1.
            self.wants_icon = not self.pending or line.endswith(("...", "…"))
            self.deadline = time.monotonic() + 120
            self.previous_title_host = ""
        elif line:
            self.wants_icon = False
            # A background window may receive several prompts before iTerm2's
            # first process update. Keep only the host bits, never the title.
            name = prompt_host(line)
            if name and not self.remote and name != self.previous_title_host:
                now = time.monotonic()
                self.early.append((now, name, self.pending if now <= self.deadline else ""))
                self.early = self.early[-16:]

    def icon_event(self, icon):
        if self.wants_icon and time.monotonic() <= self.deadline:
            label = target(icon.strip())
            if label and label not in ("ssh", "it2ssh"):
                self.pending = label
                self.wants_icon = False

    def restore(self, value, pid):
        """Only reuse the route for the same live SSH process in this pane."""
        if not pid or not isinstance(value, str) or len(value) > 65536:
            return
        try:
            saved_pid, hops = json.loads(value)
            if pid != saved_pid or not isinstance(hops, list) or not hops:
                return
            route = [(host(label), host(alias)) for label, alias in hops]
            if not all(name and alias for name, alias in route):
                return
            self.pid, self.route, self.remote = pid, route, True
            self.last_saved = value
        except (ValueError, TypeError):
            return

    def snapshot(self):
        if self.pid and self.route:
            return json.dumps([self.pid, self.route], separators=(",", ":"))
        return ""

    def observe(self, name, learn=True):
        prior = self.route[-1] if self.route else ("", "")
        alias = self.pending if time.monotonic() <= self.deadline else ""
        self.pending, self.wants_icon = "", False
        # The old prompt after a failed SSH command is not a new login.
        if prior[0] == name:
            return
        # Integration can report an FQDN while the prompt uses its short form.
        if prior[0] and not alias and short(prior[0]) == short(name) and (
                prior[0] == short(name) or name == short(prior[0])):
            return
        if not alias:
            for index in range(len(self.route) - 1, -1, -1):
                if self.route[index][0] == name:
                    del self.route[index + 1:]
                    return
        if alias and learn:
            self.book.remember(prior, name, alias)
        self.route.append((name, alias or self.book.lookup(prior, name) or name))

    def resolve(self, job, title, hostname, level, local_names, first_alias="",
                *, icon="", pid=0, attached=False):
        title_host = prompt_host(title)
        if not title_host and not SSH.match((title or "").strip()) and ":" in (icon or ""):
            title_host = prompt_host(icon)
        reported = host(hostname)
        now_remote = job in ("ssh", "it2ssh", "ssh.exe") or level in (1, 2, "1", "2")
        if not now_remote:
            # The first prompt may arrive before iTerm2 updates jobName.
            if self.remote or not title_host or title_host in local_names:
                self.previous_title_host = title_host
            if self.remote or title_host in local_names:
                self.early.clear()
                self.pending = ""
                self.wants_icon = False
            self.remote, self.pid = False, 0
            self.reported_host = ""
            self.route.clear()
            return LOCAL

        if self.pid and pid and self.pid != pid:
            self.route.clear()
            self.remote = False
            self.reported_host = self.previous_title_host = ""
        entering = not self.remote
        self.remote, self.pid = True, pid
        # At startup commandLine may describe the outer hop of an existing chain.
        # Don't teach the cache that the current inner host has the outer alias.
        now = time.monotonic()
        if entering and not attached:
            recent = []
            for stamp, name, hint in self.early:
                if name in local_names or now - stamp > 15:
                    recent.clear()
                elif not recent or name != recent[-1][0]:
                    recent.append((name, hint))
            if recent and (recent[-1][0] == title_host or SSH.match((title or "").strip())):
                # Replay a quick chain only after the actual SSH process exists.
                # Its command line belongs to the first hop, never the last.
                later = self.pending if not title_host and now <= self.deadline else ""
                for index, (name, hint) in enumerate(recent):
                    self.pending = (first_alias if index == 0 else "") or hint
                    self.deadline = now + 120
                    self.observe(name)
                self.pending = later
            elif first_alias:
                self.pending = first_alias
                self.deadline = now + 120
        self.early.clear()
        if now > self.deadline:
            self.pending = ""
        changed_title = title_host != self.previous_title_host
        changed_report = reported != self.reported_host
        self.previous_title_host, self.reported_host = title_host, reported
        confirmed = ""
        if title_host and title_host not in local_names and changed_title:
            confirmed = title_host
        elif reported and reported not in local_names and changed_report:
            confirmed = reported
        if confirmed:
            self.observe(confirmed, learn=not attached)
        return self.route[-1][1] if self.route else None


class SSHGroups:
    def __init__(self, connection, app, window_filter=None, cache=CACHE):
        self.book = AliasBook(cache)
        self.connection = connection
        self.app = app
        self.window_filter = window_filter
        self.local = {"localhost", "localhost.localdomain", "127.0.0.1"}
        self.states = {}
        self.applied = {}
        self.initial = set()
        self.attached = set()
        self.dirty = set()
        self.layout = True
        self.wake = asyncio.Event()
        self.wake.set()

    async def start(self):
        for name in (socket.gethostname(), await self.app.async_get_variable("localhostName")):
            name = host(name)
            if name:
                self.local.update((name, short(name), short(name) + ".local"))
        # Respect manual groups when attaching to an already-running terminal.
        self.initial = {t.tab_id for w in self.windows() for t in w.tabs if t.tab_group}
        self.attached = {s.session_id for w in self.windows() for t in w.tabs for s in t.all_sessions}
        for key in WATCH:
            await notifications.async_subscribe_to_variable_change_notification(
                self.connection, self.variable, iterm2.VariableScopes.SESSION.value, key, "all")
        for subscribe in (notifications.async_subscribe_to_new_session_notification,
                          notifications.async_subscribe_to_layout_change_notification,
                          notifications.async_subscribe_to_focus_change_notification):
            await subscribe(self.connection, self.structure)
        self.worker = asyncio.create_task(self.run())

    def windows(self):
        return [w for w in self.app.terminal_windows
                if self.window_filter is None or self.window_filter == w.window_id]

    async def variable(self, connection, message):
        sid = message.identifier
        if message.name in ("terminalWindowName", "terminalIconName"):
            value = json.loads(message.json_new_value or "null")
            if isinstance(value, str):
                state = self.states.setdefault(sid, SessionState(self.book))
                if message.name == "terminalWindowName":
                    state.title_event(value)
                else:
                    state.icon_event(value)
        self.dirty.add(sid)
        self.wake.set()

    async def structure(self, *_):
        self.layout = True
        self.wake.set()

    async def read(self, session):
        sid = session.session_id
        response = await rpc.async_variable(self.connection, sid, [], [*WATCH, "tty"])
        values = response.variable_response.values
        if len(values) != len(WATCH) + 1:
            return None
        job, title, hostname, level, icon, pid, tty = (json.loads(v) for v in values)
        if not tty or not job or job in ("login", "iTerm2", "iterm2-web"):
            return None
        state = self.states.setdefault(sid, SessionState(self.book))
        attached = sid in self.attached
        self.attached.discard(sid)
        first = ""
        if job in ("ssh", "it2ssh") or level in (1, 2, "1", "2"):
            if attached:
                state.restore(await session.async_get_variable(SESSION_ROUTE), pid)
            elif not state.remote or (state.pid and pid and state.pid != pid):
                first = destination(await session.async_get_variable("commandLine"))
        name = state.resolve(job, title, hostname, level, self.local, first,
                             icon=icon, pid=pid, attached=attached)
        snapshot = state.snapshot()
        if snapshot != state.last_saved:
            # Private to this iTerm2 pane. No commands, paths or account names.
            await session.async_set_variable(SESSION_ROUTE, snapshot)
            state.last_saved = snapshot
        return name

    async def refresh(self):
        full, dirty = self.layout, self.dirty
        self.layout, self.dirty = False, set()
        if full:
            await self.app.async_refresh()
        live_sessions, live_tabs = set(), set()
        for w in self.windows():
            groups = {g.name.casefold(): g for g in w.tab_groups if not g.parent_group_id}
            for tab in list(w.tabs):
                tid = tab.tab_id
                live_tabs.add(tid)
                live_sessions.update(s.session_id for s in tab.all_sessions)
                session = tab.current_session or (tab.sessions[0] if len(tab.sessions) == 1 else None)
                if not session or (not full and session.session_id not in dirty):
                    continue
                try:
                    name = await self.read(session)
                    if not name:
                        # An SSH process may already be running an editor at startup.
                        # Its next prompt or logout still needs to trigger grouping.
                        state = self.states.get(session.session_id)
                        if state and state.remote:
                            self.initial.discard(tid)
                        continue
                    if tid in self.initial:
                        self.initial.discard(tid)
                        self.applied[tid] = name
                    if self.applied.get(tid) == name:
                        continue
                    if not tab.tab_group or tab.tab_group.name.casefold() != name.casefold():
                        if name.casefold() in groups:
                            await tab.async_add_to_tab_group(groups[name.casefold()])
                        else:
                            groups[name.casefold()] = await w.async_create_tab_group(name, [tab])
                    self.applied[tid] = name
                except (iterm2.RPCException, ValueError, KeyError) as error:
                    # Tabs may move or close during an RPC. Retry on a fresh layout.
                    print("SSHGroups: will resync", type(error).__name__, flush=True)
                    self.layout = True
        if full:
            self.initial.intersection_update(live_tabs)
            self.attached.intersection_update(live_sessions)
            self.states = {k: v for k, v in self.states.items() if k in live_sessions}
            self.applied = {k: v for k, v in self.applied.items() if k in live_tabs}

    async def run(self):
        while True:
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=30)
            except asyncio.TimeoutError:
                self.layout = True
            await asyncio.sleep(.14)  # coalesce title, job, and layout notifications
            self.wake.clear()
            try:
                await self.refresh()
            except Exception as error:
                print("SSHGroups: retrying after", type(error).__name__, flush=True)
                self.layout = True
                await asyncio.sleep(1)
                self.wake.set()


async def main(connection):
    if not iterm2.capabilities.supports_tab_groups(connection):
        print("SSHGroups requires iTerm2 with native tab groups.")
        return
    app = await iterm2.async_get_app(connection)
    # The Scripts menu can start another copy while AutoLaunch is active.
    # An advisory lock is released automatically on process exit.
    lock = None
    try:
        CACHE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = (CACHE.parent / "running.lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("SSHGroups is already running.")
        return
    except OSError:
        print("SSHGroups: local state directory unavailable.", flush=True)
    plugin = SSHGroups(connection, app)
    await plugin.start()
    print("SSHGroups 2 active", flush=True)
    try:
        await connection.websocket.wait_closed()
    finally:
        plugin.worker.cancel()
        if lock is not None:
            lock.close()


if __name__ == "__main__":
    iterm2.run_until_complete(main)
