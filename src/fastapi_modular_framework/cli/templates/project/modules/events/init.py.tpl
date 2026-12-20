"""Project events and listeners. The dispatcher (``EventDispatcher``), its registry and discovery are the
framework's; this package only holds this project's own events and listeners.

    from {{ package }}.modules.events import Dispatcher

    @router.post("/signup")
    async def signup(dispatcher: Dispatcher):
        await dispatcher.dispatch(UserRegistered(user_id=1))
"""

from typing import Annotated

from fastapi import Depends

from fastapi_modular_framework.events.dispatcher import EventDispatcher
from fastapi_modular_framework.framework.integration import inject

#: The application's event dispatcher (resolved from the framework container).
Dispatcher = Annotated[EventDispatcher, Depends(inject(EventDispatcher))]
