# Notifications

The framework provides the notification manager and the `database`, `mail`, `sms` and `push` channels. This package
holds the project's notification classes and mail templates:

```
modules/notifications/
├── __init__.py          # `NOTIFICATIONS` and the `Notifications` dependency alias
└── templates/           # Jinja2 mail templates (welcome.txt / welcome.html are an example)
```

## Add a notification

Subclass `fastapi_modular_framework.notifications.base.Notification` (see the example in `__init__.py`), add it to `NOTIFICATIONS`, and
send it: `await notifications.send(user, WelcomeNotification(plan="free"))`. `{{ package }}/providers/notifications.py`
hands `NOTIFICATIONS` to the framework's provider; only registered classes can be rebuilt by a queue worker.

## Channels and configuration

* `database` is always available (the notification is stored; the table comes from the framework's migrations).
* `mail`: set `MAIL_DRIVER=smtp` with `MAIL_HOST`, `MAIL_FROM_ADDRESS` (and `MAIL_USERNAME`/`MAIL_PASSWORD` together,
  in your own `.env`, never committed).
* `push`: `PUSH_DRIVER=fcm` needs the optional `firebase-admin` package. `sms`: no built-in driver (register your own).
* `NOTIFICATION_DEFAULT_CHANNEL`, `NOTIFICATION_QUEUE_ENABLED` (needs the queue module, which is not enabled by default here).

None of these dependencies or credentials are installed or generated for you.

## Templates

Mail templates need the optional **Jinja2** package (`pip install Jinja2`). `welcome.txt` and `welcome.html` form the
`welcome` template (`to_mail` returns `{"template": "welcome", "context": {...}}`). The framework renders them in
Jinja's sandbox with strict undefined variables; `.html` is autoescaped; the context must be plain JSON data, and keys
that look like credentials are refused. `NOTIFICATION_TEMPLATE_DIR` is preset by `config/settings.py` to this
`templates/` directory.

Check the setup with `python manage.py notification:check` and `notification:channels`.
