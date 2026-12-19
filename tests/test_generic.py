import json
import secrets
import stat
import tempfile
import unittest
from pathlib import Path

from SSHGroups.SSHGroups import AliasBook, SessionState, destination


class AliasLearningTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "state" / "aliases.json"
        self.book = AliasBook(self.file)
        self.s = SessionState(self.book)

    def read(self, t, first="", pid=111, attached=False, icon=""):
        self.s.title_event(t)
        if icon:
            self.s.icon_event(icon)
        return self.s.resolve(
            "ssh", t, "mac", 0, {"mac"}, first, pid=pid, attached=attached, icon=icon
        )

    def test_two_hops_before_job_notification(self):
        for title in ["u@mac:~", "ssh front", "u@jump:~", "ssh backend", "u@db-02:~"]:
            self.s.title_event(title)
            self.s.resolve("zsh", title, "mac", 0, {"mac"})
        self.assertFalse(self.file.exists())
        self.assertEqual(
            self.s.resolve("ssh", "u@db-02:~", "mac", 0, {"mac"}, "front", pid=111),
            "backend",
        )
        self.assertEqual(self.s.route, [("jump", "front"), ("db-02", "backend")])
        self.assertEqual(self.read("u@jump:~"), "front")
        self.assertEqual(self.book.lookup(("jump", "front"), "db-02"), "backend")

    def test_second_login_in_progress_when_process_detected(self):
        self.s.title_event("u@jump:~")
        self.s.title_event("ssh second")
        self.assertEqual(
            self.s.resolve("ssh", "ssh second", "mac", 0, {"mac"}, "first", pid=111),
            "first",
        )
        self.assertEqual(self.read("u@node:~"), "second")

    def test_roundtrip(self):
        a, b = ["alias-" + secrets.token_hex(4) for _ in range(2)]
        self.assertEqual(self.read("u@jump.domain:~", a), a)
        self.read("ssh -p 2222 me@" + b)
        self.assertEqual(self.read("u@node-07: /path"), b)
        state = self.s.snapshot()
        self.s = SessionState(AliasBook(self.file))
        self.s.restore(state, 111)
        self.assertEqual(self.read("u@node-07: /path", a, attached=True), b)
        self.assertEqual(self.read("vim"), b)
        self.assertEqual(self.read("u@jump.domain:~"), a)
        self.assertEqual(self.read("u@node-07:~"), b)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        content = self.file.read_text()
        self.assertFalse(
            any(x in content for x in ("u@", "/path", "ssh -", "2222", "me@"))
        )
        self.assertEqual(len(json.loads(content)["bindings"]), 2)

    def test_context_collision(self):
        for source, alias in [("hub-a", "test"), ("hub-b", "prod")]:
            self.s = SessionState(self.book)
            self.read("u@" + source + ":~", source)
            self.read("ssh " + alias)
            self.assertEqual(self.read("u@node:~"), alias)
        for source, alias in [("hub-a", "test"), ("hub-b", "prod"), ("hub-c", "node")]:
            self.s = SessionState(AliasBook(self.file))
            self.read("u@" + source + ":~", source)
            self.assertEqual(self.read("u@node:~"), alias)

    def test_no_guess_if_ambiguous(self):
        for alias in ["staging", "production"]:
            self.s = SessionState(self.book)
            self.assertEqual(self.read("u@foo:~", alias), alias)
        self.assertEqual(AliasBook(self.file).lookup(("", ""), "foo"), "")
        self.s = SessionState(self.book)
        self.assertEqual(self.read("u@foo:~", "staging"), "staging")

    def test_failed_connection(self):
        self.assertIsNone(self.read("ssh -p 22 nobody@doesnt-exist", "doesnt-exist"))
        self.assertFalse(self.file.exists())
        self.s = SessionState(self.book)
        self.read("u@jump:~", "jump")
        self.read("ssh staging")
        self.assertEqual(self.read("u@jump:~"), "jump")
        self.assertNotIn("staging", self.file.read_text())

    def test_new_process_does_not_inherit_route(self):
        self.read("u@jump:~", "gateway")
        value = self.s.snapshot()
        self.s = SessionState(self.book)
        self.s.restore(value, 222)
        self.assertEqual(self.s.route, [])
        self.assertEqual(self.read("u@fresh:~", "different", pid=222), "different")

    def test_attached_does_not_learn_wrong_outer_host(self):
        self.assertEqual(
            self.read("u@server-internal:~", "different", attached=True),
            "server-internal",
        )
        self.assertFalse(self.file.exists())

    def test_unknown_title_uses_host(self):
        self.read("u@jump:~", "gateway")
        self.assertEqual(self.read("u@unknown.example:~"), "unknown.example")
        self.assertEqual(self.read("u@jump:~"), "gateway")

    def test_clipped_window_title(self):
        self.read("u@jump:~", "gateway")
        self.read("ssh -oUpdateHostKeys=no -oBatchMode=yes      ", icon="devbox")
        self.assertEqual(self.read("u@node1:~"), "devbox")

    def test_multiple_hops(self):
        for i in range(12):
            self.read(f"ssh node{i}")
            self.assertEqual(self.read(f"admin@cloud-{i}:~"), f"node{i}")
        for i in reversed(range(11)):
            self.assertEqual(self.read(f"admin@cloud-{i}:~"), f"node{i}")

    def test_parse(self):
        for line, value in [
            ('ssh -p 22 -J u@jump -i "/my key" u@abc foo', "abc"),
            ('exec /opt/local/bin/ssh -tt -o "ProxyJump=a,b" user@build', "build"),
            ("ssh ssh://u@[2001:db8::1]:2200", "2001:db8::1"),
            ("command ssh -vvv -Ffile foo", "foo"),
            ("ssh 192.0.2.1", "192.0.2.1"),
            ("ssh -p 22 -- host.example", "host.example"),
            ("ssh -oPort=22", ""),
            ('ssh "host;eval"', ""),
            ("ssh $VAR", ""),
        ]:
            self.assertEqual(destination(line), value)

    def test_cache_unreadable(self):
        self.file.parent.mkdir()
        self.file.write_text("broken")
        self.s = SessionState(AliasBook(self.file))
        self.assertEqual(self.read("u@vm:~", "jump"), "jump")
        self.assertEqual(self.file.read_text(), "broken")

    def test_distinct_domains(self):
        self.read("u@build.a:~", "blue")
        self.read("ssh green")
        self.assertEqual(self.read("u@build.b:~"), "green")
        self.assertEqual(self.read("u@build.a:~"), "blue")


if __name__ == "__main__":
    unittest.main()
