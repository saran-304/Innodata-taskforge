"""Feature tests: Click runs ``async def`` command callbacks."""

import asyncio

import pytest

import click
from click.testing import CliRunner


def test_async_command_runs_and_echoes():
    @click.command()
    @click.option("--name", default="world")
    async def cli(name):
        await asyncio.sleep(0)
        click.echo(f"hello {name}")

    result = CliRunner().invoke(cli, ["--name", "async"])

    assert result.exception is None, result.output
    assert result.exit_code == 0
    assert result.output == "hello async\n"


def test_async_command_return_value_is_awaited():
    @click.command()
    async def cli():
        await asyncio.sleep(0)
        return {"status": "completed"}

    result = CliRunner().invoke(cli, [], standalone_mode=False)

    assert result.exception is None
    assert result.return_value == {"status": "completed"}


def test_main_returns_awaited_value_without_runner():
    @click.command()
    @click.argument("value", type=int)
    async def cli(value):
        await asyncio.sleep(0)
        return value * 2

    assert cli.main(["21"], standalone_mode=False) == 42


def test_context_is_available_inside_coroutine():
    @click.command()
    @click.option("--count", type=int, default=3)
    async def cli(count):
        await asyncio.sleep(0)
        ctx = click.get_current_context()
        click.echo(f"{ctx.info_name}:{ctx.params['count']}")

    result = CliRunner().invoke(cli, ["--count", "5"], prog_name="tool")

    assert result.exit_code == 0
    assert result.output == "tool:5\n"


def test_pass_context_with_async_callback():
    @click.command()
    @click.pass_context
    async def cli(ctx):
        await asyncio.sleep(0)
        ctx.obj = "set-in-coroutine"
        return ctx.obj

    result = CliRunner().invoke(cli, [], standalone_mode=False)

    assert result.return_value == "set-in-coroutine"


def test_async_group_and_subcommand():
    calls = []

    @click.group()
    async def cli():
        await asyncio.sleep(0)
        calls.append("group")

    @cli.command()
    async def sub():
        await asyncio.sleep(0)
        calls.append("sub")
        click.echo("sub done")

    result = CliRunner().invoke(cli, ["sub"])

    assert result.exit_code == 0, result.output
    assert result.output == "sub done\n"
    assert calls == ["group", "sub"]


def test_click_exception_raised_in_coroutine_is_reported():
    @click.command()
    async def cli():
        await asyncio.sleep(0)
        raise click.ClickException("remote failure")

    result = CliRunner().invoke(cli, [])

    assert result.exit_code == 1
    assert "Error: remote failure" in result.output


def test_ctx_exit_inside_coroutine_sets_exit_code():
    @click.command()
    @click.pass_context
    async def cli(ctx):
        await asyncio.sleep(0)
        ctx.exit(3)

    result = CliRunner().invoke(cli, [])

    assert result.exit_code == 3


def test_ctx_invoke_runs_async_callback():
    async def helper(value):
        await asyncio.sleep(0)
        return value + 1

    @click.command()
    @click.pass_context
    def cli(ctx):
        click.echo(str(ctx.invoke(helper, 41)))

    result = CliRunner().invoke(cli, [])

    assert result.exit_code == 0
    assert result.output == "42\n"


def test_running_event_loop_raises_runtime_error():
    @click.command()
    async def cli():
        return "never"

    async def main():
        with pytest.raises(RuntimeError, match="event loop"):
            cli.main([], standalone_mode=False)

    asyncio.run(main())
