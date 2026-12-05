"""Generate Unix man pages from Click commands."""

from __future__ import annotations

from click.core import Argument
from click.core import Command
from click.core import Group


def _escape(value: object) -> str:
    """Escape text for safe use in a roff man page."""
    lines = str(value).splitlines()
    escaped = []

    for line in lines:
        line = line.replace("\\", r"\e")
        line = line.replace('"', r"\(dq")
        line = line.replace("-", r"\-")
        if line.startswith((".", "'")):
            line = r"\&" + line
        escaped.append(line)

    return "\n".join(escaped)


def _escape_label(value: object) -> str:
    """Escape descriptions without altering option-name hyphens."""
    text = str(value).replace("\\", r"\e").replace('"', r"\(dq")
    if text.startswith((".", "'")):
        text = r"\&" + text
    return text


def _context(command: Command, prog_name: str):
    return command.make_context(prog_name, [], resilient_parsing=True, color=False)


def _parameter_lines(command: Command, ctx) -> tuple[list[str], list[str]]:
    options: list[str] = []
    arguments: list[str] = []

    for param in command.get_params(ctx):
        record = param.get_help_record(ctx)
        if not record:
            continue

        label, description = record
        line = _escape_label(label)
        if description:
            line += f"  {_escape(description)}"

        if isinstance(param, Argument):
            arguments.append(line)
        else:
            options.append(line)

    return options, arguments


def _command_lines(command: Group, ctx) -> list[str]:
    lines: list[str] = []
    for name in command.list_commands(ctx):
        subcommand = command.get_command(ctx, name)
        if subcommand is None or subcommand.hidden:
            continue
        summary = subcommand.get_short_help_str(limit=200)
        line = _escape_label(name)
        if summary:
            line += f"  {_escape(summary)}"
        lines.append(line)
    return lines


def make_man_page(
    command: Command,
    *,
    prog_name: str | None = None,
    section: int = 1,
) -> str:
    """Return a deterministic roff man page for a Click command or group."""
    if not isinstance(command, Command):
        raise TypeError("command must be a click.Command")
    if not isinstance(section, int) or not 1 <= section <= 9:
        raise ValueError("section must be an integer from 1 to 9")

    name = prog_name or command.name or "command"
    ctx = _context(command, name)

    try:
        usage = command.get_usage(ctx).removeprefix("Usage:").strip()
        options, arguments = _parameter_lines(command, ctx)

        title = _escape_label(name.upper())
        summary = command.short_help or command.help or "command-line application"
        parts = [
            f'.TH "{title}" "{section}" "" "Click" "User Commands"',
            ".SH NAME",
            f"{_escape_label(name)} \\- {_escape(summary).splitlines()[0]}",
            ".SH SYNOPSIS",
            ".nf",
            _escape(usage),
            ".fi",
        ]

        if command.help:
            parts.extend([".SH DESCRIPTION", ".PP", _escape(command.help)])

        if arguments:
            parts.extend([".SH ARGUMENTS", ".nf", *arguments, ".fi"])

        if options:
            parts.extend([".SH OPTIONS", ".nf", *options, ".fi"])

        if isinstance(command, Group):
            commands = _command_lines(command, ctx)
            if commands:
                parts.extend([".SH COMMANDS", ".nf", *commands, ".fi"])

        if command.epilog:
            parts.extend([".SH NOTES", ".PP", _escape(command.epilog)])

        return "\n".join(parts) + "\n"
    finally:
        ctx.close()


__all__ = ["make_man_page"]
