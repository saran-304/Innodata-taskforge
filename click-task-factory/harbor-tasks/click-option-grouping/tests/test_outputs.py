"""Feature tests: ``@click.option(group=...)`` help sections."""

import pytest

import click
from click.testing import CliRunner


def help_text(cli, args=("--help",)):
    result = CliRunner().invoke(cli, list(args), terminal_width=80)
    assert result.exit_code == 0, result.output
    return result.output


def section(output, heading):
    """Return the lines of one help section (heading excluded)."""
    lines = output.splitlines()
    start = lines.index(f"{heading}:") + 1
    body = []
    for line in lines[start:]:
        if line and not line.startswith(" "):
            break
        body.append(line)
    return "\n".join(body)


def build():
    @click.command()
    @click.option("--host", group="Network", help="Server host.")
    @click.option("--verbose", is_flag=True, help="Chatty output.")
    @click.option("--port", type=int, group="Network", help="Server port.")
    @click.option("--user", group="Authentication", help="Login name.")
    def cli(host, verbose, port, user):
        click.echo(f"{host}|{verbose}|{port}|{user}")

    return cli


def test_grouped_options_get_their_own_sections():
    output = help_text(build())

    network = section(output, "Network")
    auth = section(output, "Authentication")
    options = section(output, "Options")

    assert "--host" in network and "Server host." in network
    assert "--port" in network and "Server port." in network
    assert "--user" in auth and "Login name." in auth
    assert "--verbose" in options and "--help" in options
    assert "--host" not in options and "--user" not in options
    assert "--port" not in auth


def test_section_order_is_options_then_groups_by_first_use():
    output = help_text(build())

    positions = [
        output.index("\nOptions:\n"),
        output.index("\nNetwork:\n"),
        output.index("\nAuthentication:\n"),
    ]
    assert positions == sorted(positions)


def test_option_order_inside_group_follows_declaration():
    network = section(help_text(build()), "Network")

    assert network.index("--host") < network.index("--port")


def test_parsing_is_not_affected_by_groups():
    result = CliRunner().invoke(
        build(), ["--port", "8080", "--host", "example", "--user", "me"]
    )

    assert result.exit_code == 0
    assert result.output == "example|False|8080|me\n"


def test_group_attribute_is_stored_and_normalized():
    opt = click.Option(["--host"], group="  Network  ")
    plain = click.Option(["--debug"], is_flag=True)

    assert opt.group == "Network"
    assert plain.group is None


def test_invalid_group_values_are_rejected():
    # A valid group must be accepted, so the errors below come from validation
    # of the value and not from an unknown keyword argument.
    assert click.Option(["--ok"], group="Valid").group == "Valid"

    with pytest.raises(ValueError):
        click.Option(["--x"], group="   ")

    with pytest.raises(TypeError, match="string"):
        click.Option(["--y"], group=5)


def test_group_command_keeps_commands_section_last():
    @click.group()
    @click.option("--profile", group="Config")
    def cli(profile):
        pass

    @cli.command()
    def run():
        pass

    output = help_text(cli)

    assert "--profile" in section(output, "Config")
    assert output.index("\nOptions:\n") < output.index("\nConfig:\n")
    assert output.index("\nConfig:\n") < output.index("\nCommands:\n")


def test_hidden_options_do_not_create_empty_sections():
    @click.command()
    @click.option("--secret", hidden=True, group="Internal")
    @click.option("--name", group="General")
    def cli(secret, name):
        pass

    output = help_text(cli)

    assert "Internal:" not in output
    assert "--name" in section(output, "General")
