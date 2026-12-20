"""Event system: events, listeners, dispatcher, discovery.

Importing this package has no side effects and does not scan for listeners.
"""

from fastapi_modular_framework.events.base import Event
from fastapi_modular_framework.events.contracts import Listener, ListenerQueue, ShouldQueue
from fastapi_modular_framework.events.dispatcher import DispatchResult, EventDispatcher, ListenerFailure, ListenerInfo
from fastapi_modular_framework.events.exceptions import (
    DuplicateListenerError,
    EventContextError,
    EventDispatcherClosedError,
    EventException,
    InvalidEventError,
    InvalidEventNameError,
    InvalidListenerError,
    ListenerDiscoveryError,
    ListenerResolutionError,
)

__all__ = [
    "DispatchResult",
    "DuplicateListenerError",
    "Event",
    "EventContextError",
    "EventDispatcher",
    "EventDispatcherClosedError",
    "EventException",
    "InvalidEventError",
    "InvalidEventNameError",
    "InvalidListenerError",
    "Listener",
    "ListenerDiscoveryError",
    "ListenerFailure",
    "ListenerInfo",
    "ListenerQueue",
    "ListenerResolutionError",
    "ShouldQueue",
]
