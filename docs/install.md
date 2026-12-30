# Install and uninstall

This document tells you how to install the `dream` tool and its three skills for your user, and how to remove them.

## Requirements

- Python 3.11 or later. The tool uses only the standard library.
- Git.
- An API key of the provider that you use (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in the environment). See [billing-and-retention.md](./billing-and-retention.md) before you get a key.

## Install on Linux, macOS and WSL

Run the installer from a clone of this repository:

```bash
bash scripts/install.sh            # install or update
bash scripts/install.sh --dry-run  # show the actions, write nothing
```

The installer does these things:

1. It makes a private virtual environment in `~/.local/share/dream/venv` and installs the package in it. It installs from a temporary copy, so it writes nothing into the clone.
2. It writes two launchers, `~/.local/bin/dream` and `~/.local/bin/dream-now`. If `~/.local/bin` is not in `PATH`, it tells you.
3. It copies the skills `dream`, `dream-now` and `dream-kickoff` into `~/.claude/skills/` and `~/.agents/skills/`.

Options:

| Option | Effect |
| --- | --- |
| `--no-venv` | Make no virtual environment. The launchers run `python3 -m dream` with `PYTHONPATH` set to `src/` of the clone. Do not move or delete the clone. |
| `--name-prefix PREFIX` | Install each skill with `PREFIX` before its name. Use it when a skill with the same name exists. |
| `--dry-run` | Print the actions. Write nothing. |

Rules of the installer:

- It copies files. It makes no symbolic link.
- It never replaces a file that it did not install. It reports a conflict, keeps the file and continues. Exit code 1 means that a conflict remains.
- It makes no `cron` entry, no systemd unit and no scheduled task. See [scheduler.md](./scheduler.md).
- It changes no file of a target repository. A second run gives the same files.

## Skill names in each agent

| Agent | Skill directory that the installer uses | How you start the skill |
| --- | --- | --- |
| Claude Code | `~/.claude/skills/` | `/dream` or `/dream-now` |
| Codex | `~/.agents/skills/` | `$dream` or `$dream-now`, or select it with `/skills` |
| GitHub Copilot CLI | `~/.agents/skills/` | `/dream` or `/dream-now` in the prompt |

The installer does not write to `~/.copilot/skills/`, so that Copilot does not show the skill two times. Copilot reads `~/.agents/skills/`.

For a repository-wide kickoff audit, start the `dream-kickoff` skill with the same harness syntax. See [Kickoff readiness](kickoff.md). The CLI entry is `dream kickoff`.

In a shell, the memory commands are `dream` and `dream-now`. `dream` is the same as `dream submit`. `dream-now` is the same as `dream now`.

In Codex, `$dream` starts an agent review by default. Ask for batch mode to use the provider. The shell command `dream` always selects the batch workflow when you give it no arguments. Updating the clone does not update installed skills or launchers.

Claude Code: third parties report a built-in `/dream` command. The official documentation does not describe it. If it exists, a personal skill with the same name replaces it in a local terminal session. If you want to keep both, install with `--name-prefix`.

## After the install

1. Copy [sample-config.toml](./sample-config.toml) to the configuration directory as `config.toml`. See [configuration.md](./configuration.md).
2. Run `dream doctor` in a repository. It examines the configuration, the credentials, the sources and the installation.
3. Authorize the repository with `dream authorize`. No data leaves the machine before this step.

## Windows

This version has no installer for Windows. The installer is a Bash script. To use the tool in Windows (not in WSL), do these steps by hand:

1. Make a virtual environment and install the package from the clone: `py -m venv %LOCALAPPDATA%\dream\venv`, then `%LOCALAPPDATA%\dream\venv\Scripts\python -m pip install --no-deps .`
2. Put `%LOCALAPPDATA%\dream\venv\Scripts` in `PATH`, or start the commands with the full path.
3. Copy the skill folders in `skills\` into `%USERPROFILE%\.claude\skills\` and `%USERPROFILE%\.agents\skills\`.

The skill paths on Windows are expected, not verified. The research record has no check of them.

## Windows and WSL are separate installs

A Windows install and a WSL install have separate homes. Each has its own configuration, its own state, its own authorizations and its own skills.

The agents also keep separate session stores. A session that ran in Windows is in the Windows profile directory. A session that ran in WSL is in the Linux home directory. The tool reads only the stores of the operating system where it runs. It does not translate a Windows path to a WSL path. Thus, to include the sessions of both systems, install and run the tool in each system.

## Uninstall

```bash
bash scripts/uninstall.sh            # remove
bash scripts/uninstall.sh --dry-run  # show the actions, remove nothing
```

The uninstaller removes only the files that have the installer marker, and the private virtual environment. It keeps the configuration and the state, and prints where they are. To remove them too, delete those directories by hand. On Windows, delete the virtual environment and the copied skill folders by hand.
