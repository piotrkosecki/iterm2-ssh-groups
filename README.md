# SSHGroups for iTerm2

SSHGroups moves the current tab into a native iTerm2 tab group when you log in over SSH. Follow a connection through a jump host, then type `exit` to move the same tab back one hop at a time.

**[Download SSHGroups.zip](https://github.com/piotrkosecki/iterm2-ssh-groups/releases/latest/download/SSHGroups.zip)** · [Release notes](https://github.com/piotrkosecki/iterm2-ssh-groups/releases/latest) · [Read the script](SSHGroups/SSHGroups.py)

| In the same tab | Active group |
| --- | --- |
| Open a local shell | `local` |
| Run `ssh jump` | `jump` |
| From there, run `ssh db` | `db` |
| Run `exit` | `jump` |
| Run `exit` again | `local` |

Groups are per window. If a matching group already exists, SSHGroups reuses it and keeps its color and capitalization. In a split tab, the focused pane decides which group the tab belongs to.

## Install

Use iTerm2 on macOS with [native tab groups](https://iterm2.com/documentation-tab-groups.html) and the [Python API](https://iterm2.com/python-api/). Tested with iTerm2 3.7.10, Python 3.13 and the `iterm2` Python package 2.33.

1. Open **iTerm2 → Settings → General → Magic** and enable **Python API**.
2. Download **[SSHGroups.zip](https://github.com/piotrkosecki/iterm2-ssh-groups/releases/latest/download/SSHGroups.zip)** from the release assets. Keep it zipped. GitHub’s automatically generated source archive has a different layout.
3. Choose **Scripts → Manage → Import** and select `SSHGroups.zip`. This is an unsigned Python script. Review the [source](SSHGroups/SSHGroups.py) before accepting the installation and any Python runtime prompt.
4. Choose **Launch** when the import finishes, or select **Scripts → SSHGroups**. Open a new tab and run your usual `ssh` command.

**Start automatically** by choosing **Scripts → Manage → Reveal Scripts in Finder** and moving the whole `SSHGroups` folder into `AutoLaunch` inside the Scripts folder. Create `AutoLaunch` if needed. If SSHGroups is already there, leave it in place. On the next iTerm2 launch it will start automatically.

## How it works

The script watches iTerm2 session metadata, title changes and the foreground SSH process. It waits for a remote host signal before moving a tab. A failed login that leaves you at the original prompt should leave the tab in place.

If you run `ssh db` and the remote shell reports `dev@node-01:~`, SSHGroups can learn that `node-01` is called `db` on this route. An explicit alias takes priority. If the command is unavailable, the script looks for an unambiguous learned alias and falls back to the reported hostname.

- **Nested SSH** works when each shell reports the current host through [iTerm2 Shell Integration](https://iterm2.com/documentation-shell-integration.html) or a compatible window title such as `user@host:~/project`. For a new nested alias, the intermediate shell also needs to expose the SSH command in its title.
- **No host signal** means the script cannot reliably detect a hop. A prompt printed on screen alone is insufficient. Check whether your shell, editor or terminal multiplexer overrides the title. Background tabs can take a few seconds to update.
- **Existing groups** are left in place at startup. Manual grouping is respected until the detected host changes. Use **Scripts → Manage → Console** to check whether the script is running.

## Local data and removal

SSHGroups runs on your Mac. It does not open SSH connections, send keystrokes, read terminal scrollback or change shell startup files. It inspects SSH command metadata to identify the destination. Group labels come from shell-controlled metadata and are a visual aid only. Verify the host yourself before sensitive operations.

Learned hostnames, aliases and their origins are stored in `~/Library/Application Support/iTerm2/SSHGroups/aliases.json`. Treat that file as private. The live route and process ID are also kept in the pane’s `user.sshGroupsRoute` variable so a script restart can recover an active connection.

To reset learned aliases, stop the script in **Scripts → Manage → Console**, remove `aliases.json` and start it again. To uninstall, stop the script, remove the `SSHGroups` folder from Scripts or AutoLaunch and optionally remove its data folder. Existing tab groups stay in iTerm2.

## Test and package

From the repository root on macOS, with Python 3.13 installed, run the following commands.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install 'iterm2==2.33'
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/package.py
```

The tests use synthetic session events and temporary files. They require no SSH server. The build writes `dist/SSHGroups.zip` with only the script, `setup.cfg` and `metadata.json`.
