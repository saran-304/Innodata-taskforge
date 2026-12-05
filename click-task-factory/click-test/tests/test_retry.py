"""Tests for click.retry decorator."""
import time
from unittest.mock import patch

import click
from click.testing import CliRunner


def test_retry_on_exception():
    """Test that retry decorator retries on specified exception."""
    call_count = 0

    @click.command()
    @click.retry(attempts=3, exceptions=(ValueError,))
    def cli():
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise ValueError("fail first time")
        click.echo("success")

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert result.output == "success\n"
    assert call_count == 2


def test_retry_exhaustion():
    """Test that retry decorator re-raises after exhausting attempts."""
    call_count = 0

    @click.command()
    @click.retry(attempts=2, exceptions=(ValueError,))
    def cli():
        nonlocal call_count
        call_count += 1
        raise ValueError("always fail")

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code != 0
    assert isinstance(result.exception, ValueError)
    assert str(result.exception) == "always fail"
    assert call_count == 2


def test_retry_backoff():
    """Test that retry decorator respects backoff delay."""
    call_count = 0
    sleep_times = []

    @click.command()
    @click.retry(attempts=3, exceptions=(ValueError,), backoff=0.1)
    def cli():
        nonlocal call_count
        call_count += 1
        raise ValueError("fail")

    with patch("time.sleep") as mock_sleep:
        mock_sleep.side_effect = lambda x: sleep_times.append(x)
        runner = CliRunner()
        result = runner.invoke(cli, [])

    assert result.exit_code != 0
    assert call_count == 3
    assert len(sleep_times) == 2
    assert all(t == 0.1 for t in sleep_times)


def test_retry_no_backoff():
    """Test that retry decorator works with zero backoff."""
    call_count = 0

    @click.command()
    @click.retry(attempts=3, exceptions=(ValueError,), backoff=0)
    def cli():
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise ValueError("fail")

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert call_count == 2


def test_retry_with_options():
    """Test that retry decorator works with click.option."""
    call_count = 0

    @click.command()
    @click.option("--name", default="test")
    @click.retry(attempts=2, exceptions=(ValueError,))
    def cli(name):
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise ValueError("fail")
        click.echo(f"hello {name}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--name", "world"])
    assert result.exit_code == 0
    assert result.output == "hello world\n"
    assert call_count == 2


def test_retry_invalid_attempts():
    """Test that retry decorator validates attempts parameter."""
    try:
        @click.retry(attempts=0)
        def cli():
            pass
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "attempts must be at least 1" in str(e)


def test_retry_invalid_backoff():
    """Test that retry decorator validates backoff parameter."""
    try:
        @click.retry(attempts=2, backoff=-1)
        def cli():
            pass
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "backoff must be non-negative" in str(e)


def test_retry_default_parameters():
    """Test that retry decorator works with default parameters."""
    call_count = 0

    @click.command()
    @click.retry()
    def cli():
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise RuntimeError("fail")
        click.echo("success")

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert result.output == "success\n"
    assert call_count == 2


def test_retry_specific_exception_only():
    """Test that retry decorator only catches specified exceptions."""
    call_count = 0

    @click.command()
    @click.retry(attempts=3, exceptions=(ValueError,))
    def cli():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise ValueError("catch this")
        if call_count == 2:
            raise RuntimeError("don't catch this")
        click.echo("success")

    runner = CliRunner()
    result = runner.invoke(cli, [])
    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
    assert str(result.exception) == "don't catch this"
    assert call_count == 2
