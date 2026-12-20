### Events

Put events in `{{ package }}/modules/events/events/` and register listeners in
`{{ package }}/modules/events/listeners/__init__.py` (`LISTENERS`); they are passed to the framework's dispatcher at boot
by `{{ package }}/providers/events.py`. See `{{ package }}/modules/events/README.md`. `python manage.py event:list` shows these listeners.
