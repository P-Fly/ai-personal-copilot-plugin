"""Registration and deterministic discovery for command modules."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
from types import ModuleType
from typing import TypeVar

from command_base import Command


_COMMAND_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
_COMMAND_TYPES: dict[str, type[Command]] = {}
_DISCOVERED_PACKAGES: set[str] = set()
_CommandType = TypeVar("_CommandType", bound=type[Command])


def register_command(command_type: _CommandType) -> _CommandType:
    """Register one concrete command class and reject invalid metadata."""

    if not issubclass(command_type, Command) or inspect.isabstract(command_type):
        raise TypeError("Registered commands must be concrete Command subclasses.")

    name = getattr(command_type, "name", "")
    help_text = getattr(command_type, "help", "")
    if not isinstance(name, str) or not _COMMAND_NAME_PATTERN.fullmatch(name):
        raise ValueError(f"Invalid command name: {name!r}")
    if not isinstance(help_text, str) or not help_text.strip():
        raise ValueError(f"Command {name!r} must define non-empty help text.")
    if name in _COMMAND_TYPES:
        raise ValueError(f"Duplicate command name: {name}")

    _COMMAND_TYPES[name] = command_type
    return command_type


def discover_commands(package_name: str = "commands") -> tuple[type[Command], ...]:
    """Import each internal command module in deterministic filename order."""

    if package_name in _DISCOVERED_PACKAGES:
        return get_command_types()

    package = importlib.import_module(package_name)
    module_names = _command_module_names(package)
    for module_name in module_names:
        importlib.import_module(module_name)
        registrations = [
            command_type
            for command_type in _COMMAND_TYPES.values()
            if command_type.__module__ == module_name
        ]
        if len(registrations) != 1:
            raise RuntimeError(
                f"Command module {module_name!r} must register exactly one command; "
                f"found {len(registrations)}."
            )

    _DISCOVERED_PACKAGES.add(package_name)
    return get_command_types()


def _command_module_names(package: ModuleType) -> list[str]:
    """Return discoverable command module names in lexical order."""

    package_path = getattr(package, "__path__", None)
    if package_path is None:
        raise ValueError(f"Command package {package.__name__!r} has no package path.")

    return sorted(
        module_info.name
        for module_info in pkgutil.iter_modules(
            package_path,
            prefix=f"{package.__name__}.",
        )
        if module_info.name.rsplit(".", 1)[-1].endswith("_cmd")
        and not module_info.name.rsplit(".", 1)[-1].startswith("_")
    )


def get_command_types() -> tuple[type[Command], ...]:
    """Return registered command classes in discovery order."""

    return tuple(_COMMAND_TYPES.values())


def reset_registry_for_tests() -> None:
    """Clear process-global discovery state for isolated tests."""

    _COMMAND_TYPES.clear()
    _DISCOVERED_PACKAGES.clear()