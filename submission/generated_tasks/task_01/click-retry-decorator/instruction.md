# Add a `click.retry` decorator for command callbacks

The repository in `/app` is the Click command-line library (version 8.5.1, source in `/app/src/click`).
Add a public decorator `click.retry` (defined in `click/decorators.py` and exported from `click`)
that re-runs a command callback when it raises selected exceptions.

```python
@click.command()
@click.option("--count", type=int)
@click.retry(attempts=3, exceptions=ConnectionError, backoff=0.5)
def sync(count):
    ...
```

## Signature

`retry(attempts=3, exceptions=(Exception,), backoff=0)`

## Required behaviour

1. The decorator is applied to the callback function (below `@click.command()` / `@click.group()`,
   and it may be combined with `@click.option`, `@click.argument` and `@click.pass_context` in any order).
2. The callback is called at most `attempts` times with the same arguments. The first successful
   call's return value is returned.
3. Only exceptions matching `exceptions` are retried. `exceptions` may be a single exception class or a
   tuple of classes. Other exceptions are raised immediately without retrying.
4. If every attempt fails, the exception raised by the last attempt is re-raised unchanged.
5. Between two attempts (never after the last one) the decorator waits `backoff` seconds by calling
   `time.sleep(backoff)`, looked up from the `time` module at call time. No sleep happens when `backoff` is `0`.
6. `click.exceptions.Exit` (e.g. `ctx.exit()`) and `click.Abort` are never retried, even when they match
   `exceptions`.
7. The wrapper keeps the callback's `__name__`, `__doc__` and other metadata (use `functools.update_wrapper`).
8. Validation when `retry(...)` is called: `attempts` must be an `int` (not `bool`) — otherwise `TypeError`;
   `attempts < 1` → `ValueError`; `backoff` must be a non-negative number (`TypeError` / `ValueError`);
   `exceptions` must be an exception class or a non-empty tuple of exception classes — otherwise `TypeError`.
9. Applying the decorator to an already created `click.Command` object raises `TypeError`.

## Constraints

- Standard library only; keep all existing Click behaviour and tests passing.
