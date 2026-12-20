# Authentication

The framework provides authentication and RBAC: `POST <API_PREFIX>/auth/register`, `/auth/login`, `/auth/refresh`,
`/auth/logout`, plus `/users` and `/roles`. They are already part of this application (see `/docs`); this project
adds **no** login/registration routes, JWT code, password hashing or role logic.

## Protect your own routes

`dependencies.py` exposes ready-made dependencies built on the framework's `fastapi_modular_framework.dependencies.auth`:

```python
from {{ package }}.modules.auth.dependencies import AdminUser, CurrentUser


@router.get("/me")
def me(user: CurrentUser):          # needs "Authorization: Bearer <access token>"
    return {"id": user.id, "email": user.email}


@router.get("/reports")
def reports(admin: AdminUser):      # needs the "admin" role
    ...
```

Add the router to `ROUTERS` in `{{ package }}/api/router.py`.

## Configuration

* `JWT_SECRET_KEY`: a random string of at least 32 characters. **Required in production**; generate one with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"` and put it in your own `.env` (never commit it).
* `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS`, `JWT_ALGORITHM`.
* Authentication needs the database module: see "Database" in the project README for the migration limitation (the
  users/roles tables are created by the framework's migrations).
