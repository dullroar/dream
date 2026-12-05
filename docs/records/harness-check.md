# Agent harness checks

approved-on: 2026-12-04

The installer installed both launchers and both skills in a WSL user profile. With the provider credential available only to the installed `dream doctor` process, doctor reported 26 passed checks, zero warnings and zero failures. It did not make a network call. The agent invocations received no Dream provider keys.

The checks used two unrelated synthetic repositories. For the third location, they used a nested directory of the first repository. Each dry run reported that it sent nothing and changed nothing. Both repositories had empty Git status before and after the checks.

| Harness | Version | Invocation | Result |
| --- | --- | --- | --- |
| Shell | GNU Bash 5.2, Dream 0.0.1 | `dream --dry-run` and `dream-now --dry-run` | Both passed in all three locations. |
| Claude Code | 2.1.333 | `/dream` and `/dream-now` in separate print-mode invocations, with the exact dry-run command in each prompt | Both passed in all three locations. Putting two slash names in one invocation loaded only the first skill. |
| Codex | 0.169.0 | `$dream` and `$dream-now` in one `codex exec` prompt with dry-run overrides | The two exact commands exited zero in all three locations. |
| GitHub Copilot CLI | 1.0.107 | Separate prompts of the form `Use the /dream skill` or `Use the /dream-now skill`, with the dry-run override | The skill and command events show both passed in all three locations. The headless tool list needed `bash` and `skill`. Exact-command forms of the permission did not work in this setup. The executable-prefix form `shell(dream:*)` or `shell(dream-now:*)` worked. |

These checks do not cover native Windows or other harness versions. The harnesses did not start a paid Dream run. See [GitHub's CLI skill instructions](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) for the Copilot prompt syntax.
