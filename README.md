# Review Assistant

![Review Assistant title beside an android at a neon checklist terminal overlooking a cyberpunk city.](docs/review-assistant-cyberpunk-banner.png)

Review Assistant gives Codex, an AI coding assistant, a way to save important details from a chat. Ask it to remember a decision, and it can save a short note with what you decided, why, and what to do next. Review Assistant calls that note a **work receipt**. Receipts go into a journal on your computer, where a new chat can find them later.

See what that looks like over a workweek in [Maya’s case study](docs/A-Week-with-Review-Assistant.pdf) ([editable HTML](docs/A-Week-with-Review-Assistant.html)).

The case study shows an established setup. Calendar access and Morning Report email need separately configured connections. The two-chat trial works with local files.

## Try it on Windows

You’ll save one sample decision, close that chat, and look it up in a new one. You’ll need Codex, Python 3.10 or later, and a folder on a fixed local NTFS drive. Use a direct path on that drive. Network shares, linked folders, and Windows junctions are unsupported.

The trial keeps its journal in `.ra-demo` inside the extracted folder. You can use it alongside an existing installation.

### 1. Get the files and open PowerShell

1. On the GitHub repository page, select **Code**, then **Download ZIP**. In File Explorer, find the ZIP and select **Extract All**. [GitHub download instructions](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives).
2. Open the extracted folder that contains `README.md` and the `review-assistant` folder. Click the File Explorer address bar, type `powershell`, and press Enter. This opens a command window in the right folder.
3. Paste the command below and press Enter. You should see `Python` followed by a version number. If the command fails or the version is older than 3.10, install Python for Windows and reopen PowerShell. [Python downloads for Windows](https://www.python.org/downloads/windows/).

```powershell
python --version
```

### 2. Make Review Assistant available to Codex

A **skill** is a folder of instructions and scripts that Codex can use. Paste this block into the same PowerShell window to put the skill where Codex looks for it when you open this project. [Codex skill locations](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills).

```powershell
$SkillFolder = '.\.agents\skills\review-assistant'
if (-not (Test-Path -LiteralPath $SkillFolder)) {
    New-Item -ItemType Directory -Path '.\.agents\skills' -Force | Out-Null
    Copy-Item -LiteralPath '.\review-assistant' -Destination $SkillFolder -Recurse
}
Test-Path -LiteralPath "$SkillFolder\SKILL.md"
```

Look for `True`. In Codex, open the same extracted folder as your project. If the skill is missing from a new chat, restart Codex and reopen that folder.

### 3. Create an empty journal

Back in PowerShell, paste these two commands. `init` creates the trial journal. The second command checks it.

```powershell
python -B .\review-assistant\scripts\review_assistant.py --home .\.ra-demo init
python -B .\review-assistant\scripts\read_journal.py --home .\.ra-demo --summary
```

The first command should report `"backend": "filesystem"` and a `home` path ending in `.ra-demo`. The second should show `"headings": 0` for the new journal.

### 4. Save a sample decision

Paste this into a Codex chat opened in the extracted project folder. `RA Demo` is the label for this sample work.

```text
Use this project's $review-assistant skill. Keep the project folder as the working directory and run the writer at .agents/skills/review-assistant/scripts/review_assistant.py with --home .ra-demo before the log command. Save a work receipt for RA Demo.
We decided to keep the report_date column in the CSV export through the next release because the weekly sales report reads that column by name.
The next step is to check the column mapping for the overnight import before proposing a rename.
Confirm once the writer has verified the save.
```

Wait for Codex to confirm the save. If it shows the helper’s output, look for `"journal": "verified"` and `"projections": "verified"`. The journal is the main record. The projections are the daily and project copies you can browse.

### 5. Find the same decision in a fresh chat

Start a new chat in the same Codex project. Give it just this request so it has to find the saved note.

```text
Use this project's $review-assistant skill. Keep the project folder as the working directory and run .agents/skills/review-assistant/scripts/read_journal.py with --home .ra-demo. Look up the report_date decision for RA Demo in the saved journal.
Tell me what we decided, why, and what I need to check next. Point me to the receipt you used.
```

**You’ve finished the trial** when the new chat finds the decision to keep `report_date`, the report that depends on it, and the follow-up to check the overnight import. To see the saved entry yourself, open `journal.md` in the folder printed by `init` or run the command below.

```powershell
python -B .\review-assistant\scripts\read_journal.py --home .\.ra-demo --match 'RA Demo'
```

## Use Review Assistant across projects

To use the same skill in any Codex project, install a personal copy. Run this from the extracted folder. On an update, move the previous skill folder to a backup outside `.agents\skills` first. The journal stays in its own folder. [Codex skill locations](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills).

```powershell
$UserSkills = Join-Path $env:USERPROFILE '.agents\skills'
if (Test-Path -LiteralPath (Join-Path $UserSkills 'review-assistant')) {
    throw 'Move the existing review-assistant skill folder to a backup outside .agents\skills first.'
}
New-Item -ItemType Directory -Path $UserSkills -Force | Out-Null
Copy-Item -LiteralPath '.\review-assistant' -Destination $UserSkills -Recurse
Test-Path -LiteralPath (Join-Path $UserSkills 'review-assistant\SKILL.md')
```

Look for `True`, then start a fresh chat in any project. To initialize your regular journal, run `python -B .\review-assistant\scripts\review_assistant.py init` from the extracted folder. In the new chat, ask `$review-assistant` to save a decision or look up past work. Use the same journal home in each project.

If Codex lists two copies of the skill, use the project copy for the demo and the personal copy for regular work. Codex may ask before writing outside the active project. Check that the requested path is your journal home before approving.

## Where your files go

All these paths are relative to the journal home reported by `init`. For regular use, omit `--home` to use `RA_HOME` if you set it, or `%USERPROFILE%\Review Assistant` otherwise. Initialize the home you plan to use before your first save.

Use a private local journal home under your control. Keep it outside shared, synced, or Git-tracked folders and restrict write access to your account and trusted administrators. Receipts, Markdown views, and recovery files can contain readable work details, including local files in PostgreSQL mode. Details Codex reads are available in that chat.

| Path | What's inside |
| --- | --- |
| `journal.md` | The authoritative work receipts in filesystem mode. |
| `daily/` | Daily receipt views, plans, and reviews. |
| `projects/` | Receipts grouped by project. |
| `weekly/` | Weekly plans, reviews, and report drafts. |
| `backlog/` | The current task register and its supporting history. |

### Use a different folder

Choose a new, empty folder on a fixed local NTFS drive. To browse the Markdown files in Obsidian, use a private local vault. Here is an example using a folder in your Windows user directory.

```powershell
$JournalHome = Join-Path $env:USERPROFILE 'My Work Journal'
python -B .\review-assistant\scripts\review_assistant.py --home $JournalHome init
python -B .\review-assistant\scripts\read_journal.py --home $JournalHome --summary
$JournalHome
```

In both demo prompts, replace `.ra-demo` with the full path printed by `$JournalHome`. Codex may ask for permission to write outside the project folder. For regular use with a custom home, you can set `RA_HOME` in the environment that launches Codex.

## Optional PostgreSQL setup

Choose PostgreSQL when initializing a **new journal home**. First create a dedicated database and set up a role that can connect and create RA’s schema in it. Pick the connector that matches how you run PostgreSQL.

### Windows PostgreSQL client

Set `RA_PSQL_EXE` to the full path of your installed `psql.exe`. Configure a [libpq service profile](https://www.postgresql.org/docs/18/libpq-pgservice.html) for the dedicated database and store credentials through your PostgreSQL client’s usual authentication setup. Replace the example path and `ra-local` with your own values.

For remote services, use `sslmode=verify-full` and a trusted CA to verify the server’s identity. [PostgreSQL TLS setup](https://www.postgresql.org/docs/18/libpq-ssl.html).

```powershell
$env:RA_PSQL_EXE = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
$PgHome = Join-Path $env:USERPROFILE 'Review Assistant PostgreSQL'
python -B .\review-assistant\scripts\review_assistant.py --home $PgHome init --backend postgres --pg-service ra-local
```

### Existing Docker container

Use a trusted PostgreSQL container. For Docker on Windows, set `RA_DOCKER_EXE` to the full path of your installed `docker.exe`. Replace the example path, container, database, and role names.

```powershell
$env:RA_DOCKER_EXE = 'C:\Program Files\Docker\Docker\resources\bin\docker.exe'
$PgHome = Join-Path $env:USERPROFILE 'Review Assistant PostgreSQL'
python -B .\review-assistant\scripts\review_assistant.py --home $PgHome init --backend postgres --pg-container postgres-local --pg-database review_assistant_new --pg-user review_assistant
```

If Docker runs inside WSL, add `--pg-wsl-distribution` followed by the distribution name. Use `& "$env:SystemRoot\System32\wsl.exe" --list --quiet` to find it. RA uses `/usr/bin/docker` in that distribution. Set `RA_WSL_DOCKER` to its full Linux path if installed elsewhere.

### Check the PostgreSQL journal

```powershell
python -B .\review-assistant\scripts\read_journal.py --home $PgHome --summary
```

Look for `"source": "postgres"`. Set the applicable client path variable in the environment that launches Codex and restart Codex if it was already open. In both demo prompts, replace `.ra-demo` with the full `$PgHome` path. PostgreSQL holds the authoritative receipts, and the home folder holds the Markdown views, plans, reviews, and backlog.

## Troubleshooting

- **Codex can’t find the skill.** Check that the copied `review-assistant` folder contains `SKILL.md` and `scripts/`. Open the extracted repository folder as the Codex project, then start a fresh chat and invoke `$review-assistant`.
- **Codex couldn’t start the command.** Check that `python --version` and the journal summary run in PowerShell. If they work there, use the error from Codex to diagnose its shell setup. Verify the journal before retrying the save.
- **The journal is uninitialized or the fresh chat can’t find the receipt.** Check that both chats use the same `--home` or `RA_HOME`. Run `read_journal.py --summary` for that home to confirm the source and receipt count.
- **The first setup stopped and `init` asks for a new or empty folder.** If the folder contains neither `.ra-init.json` nor `.ra-config.json`, choose a new empty journal home and run `init` there. Keep the interrupted folder intact. If either file exists, use the original home and the same setup options. [Storage and recovery guide](review-assistant/references/storage.md#interrupted-setup).
- **A receipt may be pending.** Read the reported error and resolve it before trying again. Run `python -B .\review-assistant\scripts\review_assistant.py recover` with the original home selection to finish the same receipt. [Storage and recovery guide](review-assistant/references/storage.md).

## Technical reference and tests

The [technical architecture PDF](docs/Review-Assistant-Architecture.pdf) ([editable HTML](docs/Review-Assistant-Architecture.html)) describes the original deployment and its journal migration. For this package, use `recover` and the PostgreSQL `ra_portable` schema described in the [storage guide](review-assistant/references/storage.md).

Run `python -B -m unittest discover -s tests -v` from this folder. The PostgreSQL integration test runs only when a labeled disposable test container is explicitly selected. It uses the same client path settings as the connector.

## License

Unless otherwise noted, the code is available under the [MIT License](LICENSE).
