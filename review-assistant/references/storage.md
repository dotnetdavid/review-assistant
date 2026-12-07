# Storage and recovery

The writer and reader use one home and one configured journal. The default home is `%USERPROFILE%\Review Assistant`; set `RA_HOME` or pass `--home` to use a different local NTFS folder. Initialize a new folder before writing receipts.

## Filesystem

`init` defaults to filesystem storage. The authoritative journal is `journal.md`. `daily/` and `projects/` contain companion Markdown views, which an Obsidian vault can display. Plans and reviews remain Markdown in `daily/` and `weekly/`, and backlog records live in `backlog/`.

## PostgreSQL

Choose PostgreSQL with `init --backend postgres` for a new home and a dedicated database. The setup binds the home to a unique database journal ID and uses the `ra_portable` schema. A mismatch stops the operation. Use an existing database role that can initialize that schema and read and write its objects. Store connection credentials in the PostgreSQL client's usual credential store.

Choose one connector.

- For a Windows libpq service, set `RA_PSQL_EXE` to the absolute path of your installed `psql.exe` and pass `--pg-service <name>`. Configure the named service with [libpq's service file](https://www.postgresql.org/docs/18/libpq-pgservice.html).
- For a trusted running container, pass `--pg-container <name> --pg-database <name> --pg-user <role>`. For native Windows Docker, set `RA_DOCKER_EXE` to the absolute path of the Windows client. For Docker inside WSL, pass `--pg-wsl-distribution <name>`. Set `RA_WSL_DOCKER` only if its absolute Linux path differs from `/usr/bin/docker`.

For a remote libpq service, use `sslmode=verify-full` with a trusted CA to verify the server’s identity. [PostgreSQL TLS setup](https://www.postgresql.org/docs/18/libpq-ssl.html).

The database holds the authoritative receipts. The local Markdown views, plans, reviews, and backlog use the same folder layout as filesystem mode. This package initializes new homes. The technical reference documents the earlier deployment and its separate migration and rollback procedures.

PostgreSQL can record SQL statements in its server logs. A logged receipt write can include the receipt content in reversible hexadecimal form. Protect database logs with the same access restrictions as the journal. [PostgreSQL logging settings](https://www.postgresql.org/docs/18/runtime-config-logging.html#GUC-LOG-MIN-ERROR-STATEMENT).

## Interrupted setup

If the very first `init` stopped before writing `.ra-init.json` or `.ra-config.json`, an orphaned temporary file can cause the empty-folder check to fail. Keep that folder intact and initialize a new empty home. If either marker exists, rerun `init` using the same home, backend, and connector options so RA can reuse the saved configuration.

## Interrupted capture

The writer retains a recovery intent before writing the journal and views. Inspect a failed write before proceeding. Use `recover` on the same home to finish the original receipt. The helper verifies expected file contents before replay, checks PostgreSQL commits through a separate readback, and stops when an existing file or receipt conflicts with the retained intent. A fresh `log` creates a different receipt. Protect the journal home with appropriate access controls and backups, including its pending recovery file if one exists. For PostgreSQL, also back up the database.

