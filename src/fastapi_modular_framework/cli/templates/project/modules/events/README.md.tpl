# Events

The framework provides the event dispatcher. This package holds the project's own events and listeners:

```
modules/events/
├── __init__.py          # `Dispatcher` dependency alias
├── events/              # your event classes
└── listeners/           # `LISTENERS`: the listener registrations
```

## Add an event and a listener

1. `events/user_registered.py`: a frozen dataclass of plain data (optionally extending `fastapi_modular_framework.events.Event`).
2. `listeners/send_welcome.py`: a class with `handle(self, event)` (sync or `async`).
3. Register it in `listeners/__init__.py`: `LISTENERS = ((UserRegistered, SendWelcome),)`.

`{{ package }}/providers/events.py` passes `LISTENERS` to the framework's `EventServiceProvider`, which registers them
when the application boots. Dispatch from a route with the `Dispatcher` alias:

```python
from {{ package }}.modules.events import Dispatcher

@router.post("/signup")
async def signup(dispatcher: Dispatcher):
    await dispatcher.dispatch(UserRegistered(user_id=1, email="a@example.com"))
```

Listing: `python manage.py event:list` shows the listeners registered by this project's providers as well as the framework's.

## Notes

* Listeners run in-line by default. A listener that extends `fastapi_modular_framework.events.ShouldQueue` is handed to the background
  queue when the queue module is enabled; otherwise it runs in-line with a warning.
* `EVENT_AUTO_DISCOVERY` scans only the framework's own `fastapi_modular_framework.events.listeners` package; this project registers
  listeners explicitly through `LISTENERS`.
* `manage.py` loads this project's settings and providers (the `FRAMEWORK_SETTINGS_FACTORY` environment variable is set
  by `manage.py`; `ProjectSettings.FRAMEWORK_PROVIDER_FACTORY` names `{{ package }}.providers:provider_classes`).
