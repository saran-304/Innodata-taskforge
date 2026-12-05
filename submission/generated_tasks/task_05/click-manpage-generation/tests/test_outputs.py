from click import Argument, Command, Group, Option

from click.manpage import make_man_page


def test_generates_basic_man_page():
    command = Command(
        "hello",
        params=[
            Option(["--count", "-c"], type=int, help="Number of greetings."),
            Argument(["name"], required=True),
        ],
        help="Print a greeting.",
    )

    page = make_man_page(command)

    assert '.TH "HELLO" "1"' in page
    assert ".SH NAME" in page
    assert ".SH SYNOPSIS" in page
    assert ".SH DESCRIPTION" in page
    assert ".SH ARGUMENTS" in page
    assert ".SH OPTIONS" in page
    assert "--count" in page
    assert "Number of greetings." in page
    assert "Print a greeting." in page


def test_group_lists_visible_subcommands_only():
    group = Group("tool")
    group.add_command(Command("build", help="Build the project."))
    group.add_command(Command("secret", hidden=True, help="Hidden command."))

    page = make_man_page(group, prog_name="tool", section=8)

    assert '.TH "TOOL" "8"' in page
    assert ".SH COMMANDS" in page
    assert "build" in page
    assert "Build the project." in page
    assert "secret" not in page


def test_escapes_roff_sensitive_text():
    command = Command("safe", help="A - B\n.leading text")
    page = make_man_page(command)

    assert r"A \- B" in page
    assert r"\&.leading text" in page


def test_rejects_invalid_section():
    command = Command("hello")

    try:
        make_man_page(command, section=10)
    except ValueError as error:
        assert "section" in str(error)
    else:
        raise AssertionError("Expected ValueError")


def test_rejects_non_command():
    try:
        make_man_page("not a command")
    except TypeError as error:
        assert "click.Command" in str(error)
    else:
        raise AssertionError("Expected TypeError")
