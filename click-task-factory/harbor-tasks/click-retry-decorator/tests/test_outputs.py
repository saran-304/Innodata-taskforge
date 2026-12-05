"""Feature tests: ``click.retry`` re-runs failing command callbacks."""

import time

import pytest

import click
from click.testing import CliRunner


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []
    monkeypatch.setattr(time, "sleep", lambda seconds: recorded.append(seconds))
    return recorded


def test_succeeds_after_transient_failures(sleeps):
    calls = []

    @click.command()
    @click.retry(attempts=3, exceptions=ConnectionError)
    def cli():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("flaky")
        click.echo("synced")

    result = CliRunner().invoke(cli, [])

    assert result.exit_code == 0, result.output
    assert result.output == "synced\n"
    assert len(calls) == 3
    assert sleeps == []


def test_last_exception_is_raised_after_all_attempts(sleeps):
    calls = []

    @click.command()
    @click.retry(attempts=4, exceptions=(ValueError,))
    def cli():
        calls.append(1)
        raise ValueError(f"failure {len(calls)}")

    result = CliRunner().invoke(cli, [])

    assert len(calls) == 4
    assert isinstance(result.exception, ValueError)
    assert str(result.exception) == "failure 4"


def test_backoff_sleeps_between_attempts_only(sleeps):
    calls = []

    @click.command()
    @click.retry(attempts=3, exceptions=OSError, backoff=0.25)
    def cli():
        calls.append(1)
        raise OSError("down")

    CliRunner().invoke(cli, [])

    assert len(calls) == 3
    assert sleeps == [0.25, 0.25]


def test_unlisted_exceptions_are_not_retried(sleeps):
    calls = []

    @click.command()
    @click.retry(attempts=5, exceptions=ConnectionError)
    def cli():
        calls.append(1)
        raise KeyError("not retried")

    result = CliRunner().invoke(cli, [])

    assert len(calls) == 1
    assert isinstance(result.exception, KeyError)


def test_default_retries_three_times_on_exception(sleeps):
    calls = []

    @click.command()
    @click.retry()
    def cli():
        calls.append(1)
        raise RuntimeError("boom")

    CliRunner().invoke(cli, [])

    assert len(calls) == 3
    assert sleeps == []


def test_exit_and_abort_are_never_retried(sleeps):
    exit_calls = []
    abort_calls = []

    @click.command()
    @click.retry(attempts=3, exceptions=Exception)
    @click.pass_context
    def exits(ctx):
        exit_calls.append(1)
        ctx.exit(4)

    @click.command()
    @click.retry(attempts=3, exceptions=Exception)
    def aborts():
        abort_calls.append(1)
        raise click.Abort()

    assert CliRunner().invoke(exits, []).exit_code == 4
    assert exit_calls == [1]

    result = CliRunner().invoke(aborts, [])
    assert result.exit_code == 1
    assert abort_calls == [1]


def test_options_and_return_value_pass_through(sleeps):
    calls = []

    @click.command()
    @click.option("--count", type=int, default=1)
    @click.retry(attempts=2, exceptions=TimeoutError)
    def cli(count):
        calls.append(count)
        if len(calls) == 1:
            raise TimeoutError()
        return count * 10

    result = CliRunner().invoke(cli, ["--count", "7"], standalone_mode=False)

    assert result.return_value == 70
    assert calls == [7, 7]


def test_wrapper_preserves_callback_metadata():
    def original():
        """Original help."""

    wrapped = click.retry()(original)

    assert wrapped.__name__ == "original"
    assert wrapped.__doc__ == "Original help."


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"attempts": 0}, ValueError),
        ({"attempts": -2}, ValueError),
        ({"attempts": 1.5}, TypeError),
        ({"backoff": -1}, ValueError),
        ({"exceptions": "ValueError"}, TypeError),
        ({"exceptions": (ValueError, 3)}, TypeError),
    ],
)
def test_invalid_configuration_is_rejected(kwargs, error):
    with pytest.raises(error):
        click.retry(**kwargs)


def test_applying_to_command_object_is_rejected():
    @click.command()
    def cli():
        pass

    with pytest.raises(TypeError):
        click.retry()(cli)
