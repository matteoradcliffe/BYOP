# BYOP

BYOP v2 brings tasks, planning, focus, habits, a diary, a budget, and a long-term roadmap together in a local dashboard. The starter launches with independent storage and offline defaults. The demo adds fictional records so you can explore the full dashboard without connecting an account.

## Run v2

Install [Python 3.12 or newer](https://www.python.org/downloads/) and clone the repository. In the checkout, use the commands for your operating system.

```powershell
python -m venv .venv-v2
.\.venv-v2\Scripts\python.exe -m pip install -r requirements-v2.txt
```

On macOS or Linux:

```sh
python -m venv .venv-v2
source .venv-v2/bin/activate
python -m pip install -r requirements-v2.txt
```

Use `.\.venv-v2\Scripts\python.exe` in place of `python` in the commands below if you are on Windows and the environment is inactive.

To try the full dashboard with temporary, fictional data, run `python starter_v2.py demo`. Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and sign in with the demo password `sample-only-password`.

To use your own records, run `python starter_v2.py setup` and choose a local password. Then run `python starter_v2.py run --timezone America/New_York`, substituting your [IANA time zone](https://www.iana.org/time-zones). Your records and authentication settings live under `~/.personal-ops-base-v2`. Both commands accept the same `--data-dir` option for a location outside the checkout.

The v2 launcher binds to loopback and runs with external account integrations disabled. For an existing starter installation, the original commands below still open its existing records in the original data directory. V2 starts with a separate data directory.

## Develop locally

Make and test changes in your checkout. Keep instance-specific data, private configuration and credentials outside the repository. Run the v2 tests with `python -m unittest discover -s tests_v2`. Review `git diff --cached` before committing and pushing to the public remote.

An existing configured installation can use `python main.py dashboard`. Point `PERSONAL_OPS_ENV_FILE` at its external environment file and `PERSONAL_OPS_CONFIG_DIR` at the external configuration directory. Set `PERSONAL_OPS_PLAN_PATH` when the editable plan lives at a custom location. These paths are local to each installation.

## Original starter

Personal Ops is a private, local dashboard for tasks, an editable plan, and a focus timer. Open **Profile** to add a photo, pick colors, and set your daily mood. Use **Diary** for voice memos, **Budget** for income, spending and bills, and **Long-Term Plan** to add phases and track milestones. A new install starts with empty personal records.

### Get started

1. Install [Git](https://git-scm.com/downloads) and [Python 3.11 or newer](https://www.python.org/downloads/). On Windows, open a fresh PowerShell window after installing them. On Linux, install your distribution’s Python venv package if Python reports that `venv` or `ensurepip` is missing.
2. On this GitHub repository, open **Code → HTTPS** and copy the URL. Paste it in place of `REPOSITORY_URL`, then run these commands.

   ```sh
   git clone "REPOSITORY_URL"
   cd BYOP
   ```

3. Run setup for your operating system. Setup creates `.venv`, installs and checks the dashboard dependencies, and asks you to choose a password of at least 12 characters. Your password input stays hidden. The app opens at [http://127.0.0.1:8765](http://127.0.0.1:8765).

   **Windows PowerShell**

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
   ```

   **macOS and Linux**

   ```sh
   python3 setup_starter.py
   ```

4. Sign in with the password you chose. Press **Ctrl+C** in the terminal to stop the dashboard. Rerunning setup keeps your existing account and records.

### Start again

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

On macOS and Linux, run `.venv/bin/python dashboard.py` from the clone.

### Try the fictional demo

Add `-Demo` to either PowerShell script or `--demo` to either Python command. Demo mode uses a temporary data directory and skips the account prompt. Your own records are stored separately.

### Setup options

| What you need | PowerShell | Python |
| --- | --- | --- |
| Set up now and start later | `-NoLaunch` | `--no-launch` |
| Start without opening a browser | `-NoBrowser` | `--no-browser` |
| Use another port if 8765 is busy | `-Port 8766` | `--port 8766` |

Use the setup command for the first row. Either the setup or start command accepts the other options. If setup stops, fix the error and run the same command again.

## Optional offline Diary transcription

Diary records and plays voice memos directly in your browser. Use the dashboard on
localhost and allow microphone access when prompted. You can edit a memo’s text
and mood from its entry.

Install the local speech backend to turn recordings into editable transcripts and
suggest a mood. From the Windows clone, run these commands once.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-diary.txt
.\.venv\Scripts\python.exe diary_transcription.py
```

Restart the dashboard after setup. On macOS or Linux, use `.venv/bin/python`.
Model setup downloads the speech model once. Transcription runs on your computer.

## Data and development

The dashboard listens only on your computer. Tasks, plans, profile settings and photos, Diary recordings, budgets, and password verification data are stored in `~/.personal-ops-base` by default. Set `OPS_BASE_DATA_DIR` before setup and start to use a different directory outside the checkout. Your mood clears on the next local day. The timer saves its current state in your browser.

`dashboard.py` connects the local routes. `todos.py` and `plan.py` handle storage, and `templates/` and `static/` contain the interface. Add reusable source files to the Git allowlist and keep local data outside the checkout. Run the starter tests with `python -m unittest discover -s tests` using the project virtual environment.

[MIT License](LICENSE)
