### Notifications

Define notification classes in `{{ package }}/modules/notifications/__init__.py` (`NOTIFICATIONS`) and mail templates in
`{{ package }}/modules/notifications/templates/` (needs the optional Jinja2 package; `NOTIFICATION_TEMPLATE_DIR` is
preset). Mail/push drivers and their credentials are configured in your own `.env`; nothing is generated for them.
Check with `python manage.py notification:check`.
