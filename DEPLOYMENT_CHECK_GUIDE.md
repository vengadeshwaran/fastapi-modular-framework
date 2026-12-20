# Deployment check guide: `fastapi-modular check --deploy`

Read-only readiness check for the **current configuration** (environment variables and `.env`). It never writes,
never connects to a database or Redis, and never prints a secret value, a connection URL or a traceback.

```bash
fastapi-modular check --deploy          # human-readable
fastapi-modular check --deploy --json   # machine-readable (CI)
python manage.py check --deploy         # same command in a generated project
```

`check` without `--deploy` exits **2** with a usage hint. The command is part of the always-loaded `core` module,
so a core-only project can run it; it imports nothing from auth, database or any optional package.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | No check failed (warnings are allowed) |
| 1 | At least one deployment-blocking check is `FAIL` |
| 2 | Usage error (missing `--deploy`) |

## Statuses

`PASS`, `WARN` (review it, does not block), `FAIL` (blocks the deployment). A check that does not apply (for example
`jwt_secret` when the `auth` module is not active) is reported as `PASS` with a "Not applicable" message.

## Checks

| id | PASS | WARN | FAIL |
|---|---|---|---|
| `environment` | ENVIRONMENT is `production` or `staging` | `development` / `testing` | configuration invalid (setting names listed) or module activation fails |
| `jwt_secret` | custom secret, 32+ chars (or auth inactive) | placeholder in development/testing; shorter than 32 chars | placeholder in staging/production |
| `debug` | `DEBUG=false` | `DEBUG=true` outside production | `DEBUG=true` in production |
| `docs` | docs off, or enabled outside production | docs served in production (`ENABLE_DOCS=true`) | – |
| `auth_rate_limit` | auth inactive, or rate limiting enabled and active | auth active, rate limiting off, **not** production | auth active, rate limiting off, **production** |
| `memory_drivers` | no memory driver in use, or not production | production with `CACHE_DRIVER=memory`, `RATE_LIMIT_DRIVER=memory` or `SCHEDULER_LOCK_DRIVER=memory` (only for active modules) | – |
| `cors` | no origins, or https origins | `http://` origin in production; `*` outside production | `*` in production |
| `production_consistency` | not production, or consistent | SQLite database or `LOG_LEVEL=DEBUG` in production | database module active in production with neither `DATABASE_URL` nor `DATABASE_PASSWORD` |

If the configuration does not even load (for example `ENVIRONMENT=production` with a placeholder secret, which the
settings validators refuse), `environment` reports `FAIL` listing the **setting names** that are invalid, and the
remaining checks still evaluate a lenient copy of the configuration so each problem is reported individually.

## JSON output

```json
{
  "environment": "production",
  "ok": false,
  "summary": {"pass": 6, "warn": 1, "fail": 1},
  "checks": [
    {"id": "auth_rate_limit", "title": "Authentication rate limiting", "status": "FAIL",
     "message": "Authentication is active but rate limiting is not, so login can be brute-forced.",
     "hint": "Add 'rate_limiting' to FRAMEWORK_MODULES and set RATE_LIMIT_ENABLED=true ..."}
  ]
}
```

(`checks` always contains all eight entries, in the order above.) `ok` is `true` exactly when the exit code is 0.

## CI usage

```bash
fastapi-modular check --deploy --json > deploy-check.json   # fails the job on exit 1
```

Run it with the **production** environment variables of the target deployment. Note that a module list that
enables `rate_limiting` together with `RATE_LIMIT_ENABLED=false` is rejected by module activation (reported as an
`environment` FAIL); to run without rate limiting leave the module out.

## Limitations

* It inspects configuration only; it does not verify that Redis/PostgreSQL are reachable (use `health`,
  `db:check`, `cache:check`, `rate-limit:check` for that).
* Secret *strength* is only length and placeholder-marker based.
