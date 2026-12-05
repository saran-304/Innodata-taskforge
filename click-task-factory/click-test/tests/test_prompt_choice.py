"""Tests for click.prompt_choice function."""
from contextlib import contextmanager
from unittest.mock import patch

import pytest

import click
from click.exceptions import Abort
from click.testing import CliRunner


@contextmanager
def patch_input(text):
    """Context manager to patch the input function."""
    with patch("click.termui._readline_prompt", return_value=text):
        yield


def test_prompt_choice_selects_valid():
    """Test that prompt_choice returns the selected choice."""
    @click.command()
    def cli():
        with patch_input("2\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "b" in result.output


def test_prompt_choice_with_default():
    """Test that prompt_choice uses default on empty input."""
    @click.command()
    def cli():
        with patch_input("\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"], default="b")
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "b" in result.output


def test_prompt_choice_requires_selection_without_default():
    """Test that prompt_choice requires input when no default."""
    @click.command()
    def cli():
        with patch_input("\n2\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "b" in result.output
    assert "a selection is required" in result.output


def test_prompt_choice_invalid_number():
    """Test that prompt_choice rejects non-numeric input."""
    @click.command()
    def cli():
        with patch_input("x\n2\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "b" in result.output
    assert "please enter a number" in result.output


def test_prompt_choice_out_of_range():
    """Test that prompt_choice rejects out-of-range numbers."""
    @click.command()
    def cli():
        with patch_input("5\n2\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "b" in result.output
    assert "between 1 and 3" in result.output


def test_prompt_choice_empty_choices():
    """Test that prompt_choice raises error for empty choices."""
    with pytest.raises(ValueError, match="choices must not be empty"):
        click.prompt_choice("Select", [])


def test_prompt_choice_invalid_default():
    """Test that prompt_choice raises error for invalid default."""
    with pytest.raises(ValueError, match="default.*must be one of the choices"):
        click.prompt_choice("Select", ["a", "b"], default="c")


def test_prompt_choice_interrupt():
    """Test that prompt_choice raises Abort on interrupt."""
    def raise_interrupt(prompt, suffix):
        raise KeyboardInterrupt()

    original_prompt_func = click.termui._readline_prompt
    try:
        click.termui._readline_prompt = raise_interrupt
        with pytest.raises(Abort):
            click.prompt_choice("Select", ["a", "b"])
    finally:
        click.termui._readline_prompt = original_prompt_func


def test_prompt_choice_first_choice():
    """Test selecting the first choice."""
    @click.command()
    def cli():
        with patch_input("1\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "a" in result.output


def test_prompt_choice_last_choice():
    """Test selecting the last choice."""
    @click.command()
    def cli():
        with patch_input("3\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "c" in result.output


def test_prompt_choice_displays_choices():
    """Test that prompt_choice displays numbered choices."""
    @click.command()
    def cli():
        with patch_input("1\n"):
            result = click.prompt_choice("Select", ["a", "b", "c"])
            click.echo(result)

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert "1. a" in result.output
    assert "2. b" in result.output
    assert "3. c" in result.output
