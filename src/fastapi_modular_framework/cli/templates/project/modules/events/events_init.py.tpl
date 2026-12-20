"""Define this project's events here, one module per event or group. An event is a frozen dataclass of plain data
(ids, strings, numbers) - optionally extending ``fastapi_modular_framework.events.Event`` for a stable ``event_name``::

    from dataclasses import dataclass

    from fastapi_modular_framework.events import Event


    @dataclass(frozen=True)
    class UserRegistered(Event):
        user_id: int
        email: str
"""
