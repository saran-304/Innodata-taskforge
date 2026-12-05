# Run `async def` command callbacks in Click

The repository in `/app` is the Click command-line library (version 8.5.1, source in `/app/src/click`).
Today, if a command callback is declared with `async def`, Click calls it, gets a coroutine object back
and never runs it: nothing is printed, and `standalone_mode=False` returns the un-awaited coroutine.

Change Click so that coroutine callbacks are executed.

## Required behaviour

1. When a callback invoked through `Context.invoke` (this covers commands, groups, subcommands and
   direct `ctx.invoke(func, ...)` calls) returns an awaitable, Click runs it to completion with the
   standard library `asyncio` and returns the awaited result instead of the awaitable.
2. `Command.main(..., standalone_mode=False)` and `CliRunner.invoke(..., standalone_mode=False)`
   therefore return the coroutine's return value.
3. The Click context stays active while the coroutine runs: `click.get_current_context()`,
   `@click.pass_context` and `ctx.params` work inside `async def` callbacks.
4. Exceptions raised inside the coroutine propagate exactly like exceptions from synchronous callbacks
   (`ClickException` is reported with exit code 1, `ctx.exit(code)` sets the exit code, and so on).
5. An async group callback and an async subcommand callback in the same invocation both run, in order.
6. If an asyncio event loop is already running in the current thread, Click must not try to start a
   second loop. Instead it raises `RuntimeError` whose message contains the words `event loop`
   (close the pending coroutine first so no "never awaited" warning is emitted).
7. Synchronous callbacks keep their current behaviour and return values.

## Constraints

- Use only the Python standard library; do not add dependencies.
- Keep all existing Click behaviour and tests passing.
- Click supports Python 3.10 and newer.
