---
id: 52-installer
status: done
depends_on: [51-skills]
touches:
  - scripts/install.sh
  - scripts/uninstall.sh
  - scripts/AGENTS.md
  - tests/test_dream_install.py
  - plans/archive/dream-v1/steps/52-installer.md
lane: none
gate: bash scripts/gate.sh test_dream_install.InstallTests.test_install_twice_gives_same_result test_dream_install.InstallTests.test_existing_foreign_skill_kept_and_reported test_dream_install.InstallTests.test_alternative_name_option test_dream_install.InstallTests.test_uninstall_removes_only_our_files test_dream_install.InstallTests.test_no_scheduler_entry_made test_dream_install.InstallTests.test_files_are_copies_not_links test_dream_install.InstallTests.test_target_repository_not_changed test_dream_install.InstallTests.test_dry_run_writes_nothing
claimed_by: claude cli-default
claimed_at: "2026-12-03T19:12:55Z"
evidence: gate passed 2026-12-03 (driver-verified)
---

# Write the installer and the uninstaller

Read `AGENTS.md` and `plans/archive/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `scripts/install.sh`: install for the current user. Each script starts with a comment block that has a `Run me when:` line. Run `python3 scripts/build_indexes.py` after you add the scripts.
- The script takes the home directory from `$HOME`. The tests set `HOME` to a temporary directory. The tests never touch the real home.
- It installs the package into a private virtual environment in `~/.local/share/dream/venv` with `python3 -m venv` and `pip install --no-deps <repository path>`. It writes the launchers `dream` and `dream-now` into `~/.local/bin/`. With `--no-venv` (used by the tests, which have no network) it writes launchers that run `python3 -m dream` with `PYTHONPATH` set to the `src` directory of this repository.
- It copies each skill folder into the user skill directory of each agent. Take the directories from `docs/research/harnesses.md`. Copy the files. Do not make symbolic links. Put a marker line in each installed `SKILL.md`, so that the uninstaller knows the file.
- If a skill or a launcher with the same name exists and has no marker, do not replace it. Report the conflict, and continue with the other files. The option `--name-prefix PREFIX` installs the skills with other names. Exit with code 1 if a conflict remains.
- It does not make a cron entry, a systemd unit or a scheduled task. It changes no file of any target repository.
- A second run gives the same files. `--dry-run` prints the actions and writes nothing.
- `scripts/uninstall.sh`: remove only the files with the marker, and the virtual environment. It keeps the configuration and the state, and says where they are.
- Skip the tests on Windows (`os.name != 'posix'`). The Windows instructions are a document in step `53-user-docs`.

## Required tests

Write these tests in `tests/test_dream_install.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_install.InstallTests.test_install_twice_gives_same_result`
- `test_dream_install.InstallTests.test_existing_foreign_skill_kept_and_reported`
- `test_dream_install.InstallTests.test_alternative_name_option`
- `test_dream_install.InstallTests.test_uninstall_removes_only_our_files`
- `test_dream_install.InstallTests.test_no_scheduler_entry_made`
- `test_dream_install.InstallTests.test_files_are_copies_not_links`
- `test_dream_install.InstallTests.test_target_repository_not_changed`
- `test_dream_install.InstallTests.test_dry_run_writes_nothing`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `51-skills`: write the two thin skills.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

- 2026-12-03: the work is complete. The gate command of this step passed: 575 tests OK (2 skipped), each named test OK, `gate ok`.
- The status stays `pending` in this branch. With `status: done` here, `check_plan.py` fails with a touch overlap between later steps that become ready together. The driver records `done` and the evidence when it merges.
- The skills install to `~/.claude/skills` and `~/.agents/skills` (recommendation 1 in `docs/research/harnesses.md`).
- The tests use `--no-venv`. The venv mode (`pip install`) needs the network. Step `71-harness-check` covers it.
