"""Tests for option grouping in help output."""
import click
from click.testing import CliRunner


def test_single_option_group():
    """Test that options in a group are rendered together."""
    @click.command()
    @click.option('--host', group='Network')
    @click.option('--port', group='Network')
    def cli(host, port):
        click.echo(f"{host}:{port}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Network:" in result.output
    assert "--host" in result.output
    assert "--port" in result.output


def test_multiple_option_groups():
    """Test that multiple groups are rendered separately."""
    @click.command()
    @click.option('--host', group='Network')
    @click.option('--port', group='Network')
    @click.option('--user', group='Auth')
    @click.option('--password', group='Auth')
    def cli(host, port, user, password):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Network:" in result.output
    assert "Auth:" in result.output
    assert "--host" in result.output
    assert "--port" in result.output
    assert "--user" in result.output
    assert "--password" in result.output


def test_ungrouped_options():
    """Test that options without a group appear under 'Options'."""
    @click.command()
    @click.option('--verbose', is_flag=True)
    @click.option('--quiet', is_flag=True)
    def cli(verbose, quiet):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Options:" in result.output
    assert "--verbose" in result.output
    assert "--quiet" in result.output


def test_mixed_grouped_and_ungrouped():
    """Test that grouped and ungrouped options appear correctly."""
    @click.command()
    @click.option('--host', group='Network')
    @click.option('--verbose', is_flag=True)
    @click.option('--port', group='Network')
    def cli(host, verbose, port):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Network:" in result.output
    assert "Options:" in result.output
    assert "--host" in result.output
    assert "--port" in result.output
    assert "--verbose" in result.output


def test_grouping_does_not_affect_parsing():
    """Test that grouping doesn't affect option parsing."""
    @click.command()
    @click.option('--host', group='Network')
    @click.option('--port', type=int, group='Network')
    def cli(host, port):
        click.echo(f"{host}:{port}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--host", "localhost", "--port", "8080"])
    assert result.exit_code == 0
    assert "localhost:8080" in result.output


def test_empty_group():
    """Test that commands work with no grouped options."""
    @click.command()
    @click.option('--verbose', is_flag=True)
    def cli(verbose):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Options:" in result.output
    assert "--verbose" in result.output


def test_group_with_default():
    """Test that grouped options work with defaults."""
    @click.command()
    @click.option('--host', default='localhost', group='Network')
    def cli(host):
        click.echo(host)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "localhost" in result.output


def test_group_order():
    """Test that groups are rendered in a consistent order."""
    @click.command()
    @click.option('--b', group='B')
    @click.option('--a', group='A')
    @click.option('--c', group='C')
    def cli(a, b, c):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    # Groups should be sorted alphabetically
    a_pos = result.output.index("A:")
    b_pos = result.output.index("B:")
    c_pos = result.output.index("C:")
    assert a_pos < b_pos < c_pos


def test_group_with_arguments():
    """Test that grouping works alongside arguments."""
    @click.command()
    @click.argument('name')
    @click.option('--verbose', is_flag=True, group='Output')
    def cli(name, verbose):
        click.echo(f"{name} {verbose}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Output:" in result.output
    assert "NAME" in result.output


def test_group_preserves_help_text():
    """Test that option help text is preserved in groups."""
    @click.command()
    @click.option('--host', help='Server hostname', group='Network')
    def cli(host):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Server hostname" in result.output
