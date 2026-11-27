# Cloud database on Neon

The cloud system of record (see [architecture.md](architecture.md)) uses Lakebase Postgres on
Neon's Free plan until the project is commercial. Nothing serves venue traffic from it yet:
the Madras Curry House install still runs its own Postgres in `docker compose`.

## What exists

One Neon project in `aws-ap-southeast-2` (Sydney), Postgres 18, default branch `main`:

| Database | Holds | Migrated with |
|---|---|---|
| `void_pos` | The open-core schema, for the API running in the cloud | `alembic upgrade head` (this repo) |
| `void_pos_cloud` | The hosted product: open-core tables plus control-plane tables, with row-level security | `python -m void_pos_cloud.migrate` (void-pos-cloud) |

Connection strings live in `.env.neon` at the root of the main checkout. It is gitignored
(`.env.*`) and is never the venue install's `.env`. It holds the project id and, for each
database, a pooled and a direct URL:

| Key | Use |
|---|---|
| `VOIDPOS_DATABASE_URL` | Pooled (`-pooler` host): the API's normal traffic |
| `VOIDPOS_DATABASE_URL_UNPOOLED` | Direct: Alembic, `pg_dump`, anything that needs session state |
| `VOIDPOS_CLOUD_DATABASE_URL` | Pooled, for the hosted control plane |
| `VOIDPOS_CLOUD_DATABASE_URL_UNPOOLED` | Direct, for its migrate step |

Neon hands out `postgresql://…` URLs. The app accepts them as they are and switches them to
the psycopg 3 driver itself, so no `+psycopg` editing is needed.

## Everyday commands

Run migrations over the **direct** URL; transaction-mode pooling breaks session state.
Load the variables from `.env.neon` into the shell rather than pasting URLs into commands:

```powershell
$env:VOIDPOS_DATABASE_URL = (Select-String -Path .env.neon -Pattern '^VOIDPOS_DATABASE_URL_UNPOOLED=(.*)').Matches[0].Groups[1].Value
alembic upgrade head
alembic check
Remove-Item Env:VOIDPOS_DATABASE_URL
```

Test against Neon on a **throwaway branch**, never `main`: a branch is an instant
copy-on-write clone with its own compute.

```powershell
neon branches create --project-id <project id> --name test --parent main
neon connection-string test --project-id <project id> --database-name void_pos   # direct
# set VOIDPOS_TEST_DATABASE_URL to that URL, run pytest, then:
neon branches delete test --project-id <project id>
```

The suite gives every test its own schema, so it is slower over the network than on
SQLite but needs nothing else.

## Free plan limits

- **Storage:** 1 GB per project. Writes fail once it is full; nothing is billed.
- **Compute:** 100 CU-hours a month per project, shared by every branch's compute. The
  compute suspends after 5 minutes idle (Free can't change that), so the first query after
  a pause is slower.
- **Over quota:** connections fail with SQLSTATE `53000` until the monthly reset. Nothing
  is deleted.
- **Idle projects:** a Free project inactive for 90 days can be deleted. Never keep the only
  copy of anything here; take a `pg_dump` over the direct URL.

## Tooling

The Neon CLI (`neon`), the `neon` and `neon-postgres` agent skills, and the Neon MCP server
(OAuth, no stored key) are installed at user level for Claude Code. `neon skills status
--global` checks the skills are current.

## Later

The hosted product's ADR 0005 still plans Cloud SQL for the commercial launch. Moving is a
`pg_dump` over the direct URL and a change of connection string.
