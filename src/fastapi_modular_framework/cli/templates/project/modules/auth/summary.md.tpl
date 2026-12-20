### Authentication

The framework's login/registration/RBAC routes are already mounted. Use `CurrentUser`, `OptionalUser` and
`AdminUser` from `{{ package }}/modules/auth/dependencies.py` in your own routes (details in
`{{ package }}/modules/auth/README.md`). Set `JWT_SECRET_KEY` (32+ random characters) in your `.env`; it is required in production.
