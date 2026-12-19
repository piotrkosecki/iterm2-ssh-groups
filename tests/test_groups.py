import unittest

from SSHGroups.SSHGroups import SessionState, destination


class SessionTrackingTests(unittest.TestCase):
    def setUp(self):
        self.state = SessionState()

    def read(self, t="", job="ssh", host="mac.local", alias=""):
        self.state.title_event(t)
        return self.state.resolve(job, t, host, 0, {"mac.local", "mac"}, alias)

    def test_shell_before_job(self):
        self.assertEqual(self.read("u@jump:~", "zsh"), "local")
        self.assertEqual(self.read("u@jump:~", alias="jump"), "jump")

    def test_logout_keeps_title(self):
        self.assertEqual(self.read("u@jump:~"), "jump")
        self.assertEqual(self.read("u@jump:~", "zsh"), "local")
        self.assertIsNone(self.read("u@jump:~", alias="another"))

    def test_never_group_on_command_or_password(self):
        self.assertIsNone(self.read("ssh jump", alias="jump"))
        self.assertIsNone(self.read("u@mac:~"))
        self.assertEqual(self.read("u@mac:~", "zsh"), "local")

    def test_nested_alias_and_ordinary_commands(self):
        for title, target in [
            ("u@jump:~", "jump"),
            ("ssh db", "jump"),
            ("u@node-01: ~", "db"),
            ("ssh -p 2222 me@build", "db"),
            ("u@internal-123:~", "build"),
            ("vim", "build"),
            ("u@internal-123:~/src", "build"),
            ("u@node-01: ~", "db"),
            ("u@jump:~", "jump"),
        ]:
            self.assertEqual(self.read(title), target)

    def test_failed_nested_login(self):
        self.assertEqual(self.read("u@jump:~"), "jump")
        self.assertEqual(self.read("ssh missing"), "jump")
        self.assertEqual(self.read("u@jump:~"), "jump")
        self.assertEqual(self.read("u@independent:~"), "independent")

    def test_host_integration(self):
        self.assertEqual(self.read(host="foo.example", alias="myalias"), "myalias")
        self.assertEqual(self.read(host="bar.example"), "bar.example")
        self.assertEqual(self.read(host="foo.example"), "myalias")

    def test_unrelated_title(self):
        self.assertEqual(self.read("user@jump:~", "zsh"), "local")
        self.assertEqual(self.read("user@jump:~", "vim"), "local")

    def test_arguments(self):
        for line, value in [
            ("ssh jump", "jump"),
            ("ssh -p 23 -t -J user@jump user@db", "db"),
            ('/usr/bin/ssh "-oBatchMode=yes" "jump"', "jump"),
            ('ssh -i "/a b" -A -v foo', "foo"),
            ("ssh -tt -o ProxyJump=jump foo", "foo"),
            ("ssh -p22 a@foo", "foo"),
            ("ssh ssh://u@jump:2222", "jump"),
            ("ssh -- user@host", "host"),
            ("echo ssh foo", ""),
            ('ssh "invalid', ""),
            ('ssh "invalid;name"', ""),
            ("ssh -W foo:23 jump", "jump"),
        ]:
            self.assertEqual(destination(line), value, line)


if __name__ == "__main__":
    unittest.main()
