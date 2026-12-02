# Research record: agent harnesses

This record holds verified facts about the three coding agents. The adapter steps and the installer step of plan `dream-v1` read it. A fact is verified when you read it in the current official documentation or saw it on an installed version. Write the source for each fact (a URL, or "observed on version X"). Write "unknown" or "not accessible" when that is the truth. Do not guess.

Do not write a personal path, a user name or the text of a real session in this file. Write `~` for the home directory.

When all sections are complete, add a line `verified-on: YYYY-MM-DD` on its own line below this paragraph. The gate of step `01-research-harnesses` looks for that line.

## Claude Code

Answer each item, with the source.

- Version checked:
- User-level skill directory, and how the user starts a skill:
- Project memory store: location, file format, how a folder maps to a repository:
- Session transcript store: location, file format, how a session maps to a repository (which field holds the working directory):
- Instruction and rule files that it loads (user level and repository level):
- A documented export or read interface, if one exists:
- A native memory-maintenance or "dream" command, if one exists, and its name:

## Codex

- Version checked:
- User-level skill directory, and how the user starts a skill:
- Memory store: location, file format, how a memory maps to a repository:
- Session transcript store: location, file format, how a session maps to a repository:
- Instruction files that it loads:
- A documented export or read interface, if one exists:
- A native memory-maintenance or "dream" command, if one exists, and its name:

## Copilot

- Version checked (CLI, and the editor extension if used):
- User-level skill directory, and how the user starts a skill:
- Repository memory: what is stored on the local disk, what is stored only on the server, and if a supported interface can read the server part:
- Session history store: location, file format, how a session maps to a repository:
- Instruction files that it loads:
- A documented export or read interface, if one exists:
- A native memory-maintenance or "dream" command, if one exists, and its name:

## Name conflicts

- Does a user-level skill or a built-in command named `dream` or `dream-now` exist in any of the three agents? If yes, give the alternative names to install.

## Windows and WSL

- For each agent: are the stores of a Windows install and a WSL install separate? Where is each one?

## Synthetic examples

For each store that an adapter must parse, give one short synthetic example of a record (invented content, correct field names). The adapter steps build their test fixtures from these examples.
