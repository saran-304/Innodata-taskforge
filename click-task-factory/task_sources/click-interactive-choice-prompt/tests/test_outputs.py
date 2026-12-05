"""Feature tests: ``click.prompt_choice`` numbered selection menu."""

import pytest

import click
from click.testing import CliRunner

FRUITS = ["apple", "banana", "cherry"]


def make_cli(choices=FRUITS, **kwargs):
    @click.command()
    def cli():
        picked = click.prompt_choice("Pick a fruit", choices, **kwargs)
        click.echo(f"picked={picked}")

    return cli


def run(cli, text):
    return CliRunner().invoke(cli, [], input=text)


def test_menu_is_numbered_and_number_selects():
    result = run(make_cli(), "2\n")

    assert result.exit_code == 0, result.output
    assert "  1) apple\n  2) banana\n  3) cherry\n" in result.output
    assert "Pick a fruit: " in result.output
    assert result.output.endswith("picked=banana\n")


def test_first_and_last_numbers():
    assert run(make_cli(), "1\n").output.endswith("picked=apple\n")
    assert run(make_cli(), "3\n").output.endswith("picked=cherry\n")


def test_exact_choice_text_is_accepted():
    result = run(make_cli(), "cherry\n")

    assert result.exit_code == 0
    assert result.output.endswith("picked=cherry\n")


def test_out_of_range_number_reprompts():
    result = run(make_cli(), "7\n0\n1\n")

    assert result.exit_code == 0
    assert result.output.count("Error:") == 2
    assert "between 1 and 3" in result.output
    assert result.output.endswith("picked=apple\n")


def test_unknown_text_reprompts():
    result = run(make_cli(), "mango\n2\n")

    assert result.exit_code == 0
    assert result.output.count("Error:") == 1
    assert "mango" in result.output
    assert result.output.endswith("picked=banana\n")


def test_default_is_shown_and_used_on_empty_input():
    result = run(make_cli(default="cherry"), "\n")

    assert result.exit_code == 0
    assert "Pick a fruit [3]: " in result.output
    assert result.output.endswith("picked=cherry\n")


def test_empty_input_without_default_reprompts():
    result = run(make_cli(), "\n\n2\n")

    assert result.exit_code == 0
    assert result.output.count("Pick a fruit: ") == 3
    assert result.output.endswith("picked=banana\n")


def test_end_of_input_aborts():
    result = run(make_cli(), "")

    assert result.exit_code == 1
    assert "Aborted!" in result.output
    assert "picked=" not in result.output


def test_menu_can_go_to_stderr():
    @click.command()
    def cli():
        click.echo(click.prompt_choice("Pick", ["x", "y"], err=True))

    result = CliRunner().invoke(cli, [], input="2\n")

    assert result.exit_code == 0
    assert result.stdout == "y\n"
    assert "  1) x" in result.stderr
    assert "Pick: " in result.stderr


@pytest.mark.parametrize(
    ("choices", "kwargs", "error"),
    [
        ([], {}, ValueError),
        (["a", "a"], {}, ValueError),
        (["a", "b"], {"default": "c"}, ValueError),
        ("ab", {}, TypeError),
        (["a", 1], {}, TypeError),
    ],
)
def test_invalid_arguments_are_rejected(choices, kwargs, error):
    with pytest.raises(error):
        click.prompt_choice("Pick", choices, **kwargs)
