Implement a retry decorator for Click commands.

Add a new decorator `@click.retry(attempts=3, exceptions=(Exception,), backoff=0)` that automatically re-executes the command callback on specified exceptions, respecting the attempt count and optional delay.

Requirements:
1. The decorator wraps the command callback and catches configured exceptions.
2. When an exception occurs, sleep for `backoff` seconds (if > 0) and retry.
3. After exceeding `attempts`, re-raise the last exception.
4. The decorator must work with both @click.command() and @click.option().
5. Preserve existing Click context and parameter behavior.
6. Add tests for retry on exception, attempt exhaustion, and backoff delay.
7. Do not add third-party dependencies; use Python's standard library only.
