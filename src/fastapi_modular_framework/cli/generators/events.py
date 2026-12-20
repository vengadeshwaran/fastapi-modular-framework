"""Generators for events and listeners (files only; nothing is registered)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi_modular_framework.cli.generators.base import BaseGenerator
from fastapi_modular_framework.cli.utils.errors import InvalidNameError

if TYPE_CHECKING:
    from fastapi_modular_framework.cli.utils.naming import ComponentNames

#: Module names inside ``<package>/events`` that belong to the framework.
RESERVED_EVENT_MODULES = frozenset(
    {"base", "contracts", "discovery", "dispatcher", "exceptions", "listeners", "naming", "registry"}
)


class EventGenerator(BaseGenerator):
    """Event class in ``<package>/events/<name>.py``."""

    label = "Event"
    directory = "events"

    def parse_names(self, raw_name: str) -> ComponentNames:
        from fastapi_modular_framework.cli.utils.naming import parse_component_name  # lazy: keeps this module light
        from fastapi_modular_framework.events.exceptions import InvalidEventNameError  # lazy: keeps the CLI core free of the events module
        from fastapi_modular_framework.events.naming import derive_event_name

        names = parse_component_name(raw_name, self.suffix)
        if names.snake in RESERVED_EVENT_MODULES:
            raise InvalidNameError(
                f"'{names.pascal}' would collide with the framework module "
                f"{self.package_path('events')}/{names.snake}.py; choose another event name."
            )
        try:
            derive_event_name(names.pascal)
        except InvalidEventNameError as exc:
            raise InvalidNameError(exc.message) from exc
        return names

    def build_context(self, names: ComponentNames) -> dict[str, str]:
        from fastapi_modular_framework.events.naming import derive_event_name

        context = super().build_context(names)
        context["event_name"] = derive_event_name(names.pascal)
        return context

    def template_name(self, names: ComponentNames) -> str:
        return "events/event.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        from fastapi_modular_framework.events.naming import derive_event_name

        return (
            f"Event name: '{derive_event_name(names.pascal)}'. Create a listener with: "
            f"python manage.py make:listener <Name> --event {names.pascal}",
        )


class ListenerGenerator(BaseGenerator):
    """Listener class in ``<package>/events/listeners/<name>_listener.py``."""

    label = "Listener"
    suffix = "Listener"
    file_suffix = "_listener"
    directory = "events/listeners"
    ensure_package = True

    #: Optional event name (e.g. ``UserRegistered``) the listener is wired to.
    event: str | None = None

    def _event_names(self) -> ComponentNames | None:
        from fastapi_modular_framework.cli.utils.naming import parse_component_name  # lazy: keeps this module light

        return parse_component_name(self.event) if self.event else None

    def parse_names(self, raw_name: str) -> ComponentNames:
        from fastapi_modular_framework.cli.utils.naming import parse_component_name  # lazy: keeps this module light

        names = parse_component_name(raw_name, self.suffix)
        self._event_names()  # validate --event early
        return names

    def build_context(self, names: ComponentNames) -> dict[str, str]:
        context = super().build_context(names)
        event = self._event_names()
        if event is not None:
            context["event_class"] = event.pascal
            context["event_module"] = event.snake
        return context

    def template_name(self, names: ComponentNames) -> str:
        return "events/listener_event.py.tpl" if self.event else "events/listener.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        class_name = f"{names.pascal}{self.suffix}"
        notes = []
        event = self._event_names()
        if event is not None and not self.module_exists("events", event.snake):
            notes.append(
                f"{self.package_path('events')}/{event.snake}.py does not exist yet; create it with: "
                f"python manage.py make:event {event.pascal}"
            )
        notes.append(
            f"Not registered. Add the pair to LISTENERS in {self.package_path('providers/events.py')} "
            f"(or enable EVENT_AUTO_DISCOVERY) to activate {class_name}."
        )
        return tuple(notes)


class JobGenerator(BaseGenerator):
    """Queue job class in ``<package>/jobs/<name>.py`` (not registered automatically)."""

    label = "Job"
    directory = "jobs"
    ensure_package = True

    def parse_names(self, raw_name: str) -> ComponentNames:
        from fastapi_modular_framework.cli.utils.naming import parse_component_name  # lazy: keeps this module light

        return parse_component_name(raw_name, "Job")

    def build_context(self, names: ComponentNames) -> dict[str, str]:
        context = super().build_context(names)
        context["class_name"] = f"{names.pascal}Job" if not names.pascal.endswith("Job") else names.pascal
        return context

    def template_name(self, names: ComponentNames) -> str:
        return "queue/job.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            f"Not registered. Add {names.pascal}Job to QueueServiceProvider.JOBS in "
            f"{self.package_path('providers/queue.py')}, enable the queue module and run 'python manage.py migrate'.",
        )


class NotificationGenerator(BaseGenerator):
    """Notification class in ``<package>/notification_types/<name>.py`` (not registered automatically)."""

    label = "Notification"
    directory = "notification_types"
    ensure_package = True

    def parse_names(self, raw_name: str) -> ComponentNames:
        from fastapi_modular_framework.cli.utils.naming import parse_component_name  # lazy: keeps this module light

        return parse_component_name(raw_name, "Notification")

    def build_context(self, names: ComponentNames) -> dict[str, str]:
        context = super().build_context(names)
        pascal = names.pascal
        context["class_name"] = pascal if pascal.endswith("Notification") else f"{pascal}Notification"
        return context

    def template_name(self, names: ComponentNames) -> str:
        return "notifications/notification.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            f"Not registered. Add {names.pascal}Notification to NotificationServiceProvider.NOTIFICATIONS in "
            f"{self.package_path('providers/notifications.py')} and enable the notifications module (queued sending needs it).",
        )
