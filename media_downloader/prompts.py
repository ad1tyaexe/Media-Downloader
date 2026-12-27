"""Questionary prompt styles and small helpers.

Ctrl+C and EOF in a prompt cancel the current flow and return ``None`` so the
caller can go back to the dashboard. The prompt style follows the same colour
palette as the Rich output and falls back to plain text when colour is off.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence

import questionary
from questionary import Choice, Style

from . import engine, metadata
from .console import color_enabled
from .errors import MediaError

COLOUR_STYLE = Style(
    [
        ("qmark", "fg:#38bdf8 bold"),
        ("question", "bold #e2e8f0"),
        ("answer", "fg:#4ade80 bold"),
        ("pointer", "fg:#38bdf8 bold"),
        ("highlighted", "fg:#38bdf8 bold"),
        ("selected", "fg:#5eead4"),
        ("separator", "fg:#a78bfa"),
        ("instruction", "fg:#94a3b8"),
        ("text", "fg:#e2e8f0"),
        ("disabled", "fg:#64748b italic"),
        ("validation-toolbar", "fg:#f87171"),
        ("checkbox", "fg:#38bdf8"),
        ("checkbox-selected", "fg:#4ade80 bold"),
        ("confirm", "fg:#38bdf8 bold"),
    ]
)
PLAIN_STYLE = Style([("question", "bold"), ("selected", "bold"), ("answer", "bold")])


def current_theme() -> str:
    try:
        from . import settings

        return settings.get("terminal_theme")
    except Exception:
        return "default"


def reset_style() -> None:
    """The prompt style is computed on every prompt; nothing is cached."""
def style() -> Style:
    if not color_enabled() or current_theme() == "mono":
        return PLAIN_STYLE
    return COLOUR_STYLE


def _ask(question: Any) -> Any:
    try:
        return question.ask()
    except (KeyboardInterrupt, EOFError):
        return None


# --------------------------------------------------------------------------
# Prompt wrappers
# --------------------------------------------------------------------------

def select(
    message: str,
    choices: Sequence[Choice | str | questionary.Separator],
    default: Any = None,
    use_shortcuts: bool = False,
) -> Any:
    return _ask(
        questionary.select(
            message,
            choices=list(choices),
            default=default,
            use_shortcuts=use_shortcuts,
            use_jk_keys=False,
            style=style(),
        )
    )


def checkbox(
    message: str,
    choices: Sequence[Choice | str | questionary.Separator],
    validate: Callable[[list[Any]], bool | str] | None = None,
) -> Any:
    # Questionary requires a callable here; passing validate=None raises ValueError.
    options: dict[str, Any] = {"validate": validate} if validate is not None else {}
    return _ask(
        questionary.checkbox(
            message,
            choices=list(choices),
            style=style(),
            **options,
        )
    )


def text(
    message: str,
    default: str = "",
    validate: Callable[[str], bool | str] | None = None,
    instruction: str | None = None,
) -> str | None:
    return _ask(
        questionary.text(
            message,
            default=default,
            validate=validate,
            instruction=instruction,
            style=style(),
        )
    )


def confirm(message: str, default: bool = True) -> bool | None:
    return _ask(questionary.confirm(message, default=default, style=style()))


def press_any_key(message: str = "Press any key to return to the dashboard...") -> Any:
    return _ask(questionary.press_any_key_to_continue(message, style=style()))


# --------------------------------------------------------------------------
# Validators
# --------------------------------------------------------------------------

def validate_url_input(value: str) -> bool | str:
    text = value.strip()
    if not text:
        return True  # empty means "go back"
    try:
        metadata.validate_url(text)
    except MediaError as exc:
        return str(exc)
    return True


def validate_filename_input(value: str) -> bool | str:
    try:
        engine.safe_filename(value)
    except MediaError as exc:
        return str(exc)
    if not value.strip():
        return "Enter a filename, or go back and choose another naming option."
    return True


def validate_template_input(value: str) -> bool | str:
    try:
        engine.validate_template(value)
    except MediaError as exc:
        return str(exc)
    return True


def validate_folder_input(value: str) -> bool | str:
    text = value.strip()
    if not text:
        return "Enter an output folder."
    try:
        folder = engine.expand_path(text)
    except MediaError as exc:
        return str(exc)
    if folder.exists() and not folder.is_dir():
        return f"'{folder}' is a file, not a folder."
    return True


# --------------------------------------------------------------------------
# Common questions
# --------------------------------------------------------------------------

def ask_url(message: str = "URL (leave empty to go back):") -> str | None:
    answer = text(message, validate=validate_url_input, instruction="(Enter = go back, Ctrl+C = cancel)")
    if answer is None:
        return None
    answer = answer.strip()
    return answer or None


def ask_output_folder(default: Path | None = None) -> Path | None:
    try:
        default_path = default or engine.default_output_dir()
    except MediaError:
        default_path = Path.home() / "Downloads"
    answer = text(
        "Output folder:",
        default=str(default_path),
        validate=validate_folder_input,
        instruction="(Enter = use this folder)",
    )
    if answer is None:
        return None
    return engine.resolve_output_dir(answer)


def ask_filename(prompt: str = "Filename (without extension):") -> str | None:
    answer = text(prompt, validate=validate_filename_input)
    if answer is None:
        return None
    return answer.strip()
