### Rate limiting

The global limit is configured by `RATE_LIMIT_DEFAULT_LIMIT` / `RATE_LIMIT_DEFAULT_PERIOD`. Add policies and rules in
`{{ package }}/modules/rate_limiting/__init__.py` or protect a route with `Depends(rate_limit("policy"))`. Default driver:
`memory`. Check with `python manage.py rate-limit:check`. See `{{ package }}/modules/rate_limiting/README.md`.
