"""Tests for click.help_section decorator."""
import click
from click.testing import CliRunner


def test_single_help_section():
    """Test that a single help section is rendered."""
    @click.command()
    @click.help_section("Examples", "myapp run --foo")
    @click.option("--name")
    def cli(name):
        click.echo(f"Hello {name}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Examples:" in result.output
    assert "myapp run --foo" in result.output


def test_multiple_help_sections():
    """Test that multiple help sections are rendered in order."""
    @click.command()
    @click.help_section("Examples", "myapp run --foo")
    @click.help_section("Environment", "API_KEY=secret")
    @click.option("--name")
    def cli(name):
        click.echo(f"Hello {name}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Examples:" in result.output
    assert "myapp run --foo" in result.output
    assert "Environment:" in result.output
    assert "API_KEY=secret" in result.output
    # Verify order
    examples_pos = result.output.index("Examples:")
    environment_pos = result.output.index("Environment:")
    assert examples_pos < environment_pos


def test_no_help_sections():
    """Test that commands without help sections work normally."""
    @click.command()
    @click.option("--name")
    def cli(name):
        click.echo(f"Hello {name}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Options:" in result.output
    assert "--name" in result.output


def test_help_section_with_group():
    """Test that help sections work with groups."""
    @click.group()
    @click.help_section("Usage", "Run commands to manage resources")
    def cli():
        pass

    @cli.command()
    def sub():
        click.echo("sub command")

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "Run commands to manage resources" in result.output


def test_help_section_content_wrapping():
    """Test that help section content is wrapped properly."""
    long_content = "This is a very long line that should be wrapped by the help formatter to fit within the terminal width"
    @click.command()
    @click.help_section("Details", long_content)
    def cli():
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Details:" in result.output
    assert "This is a very long line" in result.output


def test_help_section_before_options():
    """Test that options appear before custom sections."""
    @click.command()
    @click.option("--verbose", is_flag=True)
    @click.help_section("Examples", "myapp run --verbose")
    def cli(verbose):
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    options_pos = result.output.index("Options:")
    examples_pos = result.output.index("Examples:")
    assert options_pos < examples_pos


def test_help_section_with_multiline_content():
    """Test that multiline content in help sections works."""
    content = """Line one
Line two
Line three"""
    @click.command()
    @click.help_section("Notes", content)
    def cli():
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Notes:" in result.output
    assert "Line one" in result.output
    assert "Line two" in result.output
    assert "Line three" in result.output


def test_help_section_preserves_epilog():
    """Test that help sections don't interfere with epilog."""
    @click.command(epilog="See docs for more info")
    @click.help_section("Examples", "myapp run")
    def cli():
        pass

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Examples:" in result.output
    assert "See docs for more info" in result.output
