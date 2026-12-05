import asyncio
import click
from click.testing import CliRunner


def test_async_command_callback():
    @click.command()
    async def cli():
        await asyncio.sleep(0)
        click.echo("async works")

    result = CliRunner().invoke(cli, [])
    assert result.exit_code == 0
    assert result.output == "async works\n"


def test_sync_command_callback_still_works():
    @click.command()
    def cli():
        click.echo("sync works")

    result = CliRunner().invoke(cli, [])
    assert result.exit_code == 0
    assert result.output == "sync works\n"


def test_async_callback_return_value():
    @click.command()
    async def cli():
        await asyncio.sleep(0)
        return "completed"

    result = CliRunner().invoke(cli, [], standalone_mode=False)
    assert result.exit_code == 0
    assert result.return_value == "completed"
