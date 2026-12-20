"""Dedicated exceptions for module registration and dependency resolution."""


class ModuleError(Exception):
    """Base class for every module-registry error."""


class InvalidModuleConfigurationError(ModuleError, ValueError):
    """A module specification or module configuration is malformed."""


class DuplicateModuleError(ModuleError):
    """A module name was registered twice."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"Module '{name}' is already registered.")


class UnknownModuleError(ModuleError, KeyError):
    """A module name is not present in the registry."""

    def __init__(self, name: str, available: tuple[str, ...] = (), hint: str | None = None) -> None:
        self.name = name
        self.available = available
        message = f"Unknown module '{name}'."
        if hint:
            message += f" Did you mean '{hint}'?"
        if available:
            message += f" Available modules: {', '.join(available)}."
        self.message = message
        super().__init__(message)

    def __str__(self) -> str:  # KeyError would otherwise repr() the message
        return self.message


class MissingModuleDependencyError(ModuleError):
    """A module is selected but one of its required modules is not."""

    def __init__(self, module: str, missing: tuple[str, ...]) -> None:
        self.module = module
        self.missing = missing
        super().__init__(
            f"Module '{module}' requires {', '.join(repr(m) for m in missing)}, "
            f"which {'is' if len(missing) == 1 else 'are'} not enabled. "
            f"Enable {'it' if len(missing) == 1 else 'them'} as well."
        )


class CircularModuleDependencyError(ModuleError):
    """The ``requires`` relation contains a cycle."""

    def __init__(self, cycle: tuple[str, ...]) -> None:
        self.cycle = cycle
        super().__init__("Circular module dependency: " + " -> ".join(cycle) + ".")


class ModuleLoadError(ModuleError):
    """A dotted path from a module spec could not be imported or has the wrong type."""

    def __init__(self, module: str, path: str, reason: str) -> None:
        self.module = module
        self.path = path
        super().__init__(f"Cannot load '{path}' for module '{module}': {reason}")
