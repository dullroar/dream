# Collect batch results on a schedule

A batch can take up to 24 hours. Most batches finish in less than one hour. `dream collect --all` gets the results of all authorized repositories and advances the phases that are ready. You can run it by hand, or on a schedule.

**The installer does not enable a schedule.** It makes no `cron` entry, no systemd unit and no scheduled task. The examples below are for you to add by hand, if you want them.

`dream collect` can send the next phase of a run that already started. It does not start a new dream and does not apply a change. It does not wait for a batch: it reads the state one time and stops. It holds the collect lock. A second call for the same state changes nothing and sends nothing. A failure of one run does not stop the other runs.

## Linux, macOS and WSL: cron

Run `crontab -e` and add one line. This example runs every hour at minute 17 and writes a log in the state directory:

```cron
17 * * * * "$HOME/.local/bin/dream" collect --all >> "$HOME/.local/state/dream/collect.log" 2>&1
```

- `cron` has a short `PATH`, so use the full path of the launcher.
- `cron` does not read your shell profile. Set the API key variable in the crontab or in a file that only you can read. Do not write the key in a file that Git tracks.
- In WSL, `cron` runs only while the WSL distribution runs.

## Windows: Task Scheduler

Run this command one time in a Command Prompt. It makes a task that runs every hour:

```bat
schtasks /Create /TN "dream collect" /SC HOURLY /TR "\"%LOCALAPPDATA%\dream\venv\Scripts\dream.exe\" collect --all"
```

- The path is the virtual environment of the manual Windows install in [install.md](./install.md). Change it if your install is in another place.
- The task runs as your user. The API key variable must be in your user environment.
- To remove the task: `schtasks /Delete /TN "dream collect"`.

A Windows task collects only the runs of the Windows install. A `cron` line in WSL collects only the runs of the WSL install.
