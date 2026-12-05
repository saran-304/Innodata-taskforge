# Click Retry Decorator

This task adds a `@click.retry()` decorator to Click that automatically re-executes command callbacks on specified exceptions.

## Feature

The retry decorator allows CLI developers to add automatic retry logic to commands that call external services or perform operations that may fail intermittently.

## Usage Example

```python
import click

@click.command()
@click.option('--url')
@click.retry(attempts=3, exceptions=(ConnectionError,), backoff=1.0)
def fetch_data(url):
    # May fail intermittently
    response = requests.get(url)
    click.echo(response.text)
```

## Implementation

Added `click.retry()` function in `src/click/decorators.py` that:
- Wraps command callbacks with retry logic
- Catches specified exception types
- Sleeps for configurable backoff between attempts
- Re-raises the last exception after exhausting attempts

## Tests

- `test_retry_on_exception`: Verifies retry on specified exception
- `test_retry_exhaustion`: Verifies re-raise after max attempts
- `test_retry_backoff`: Verifies backoff delay is respected
- `test_retry_no_backoff`: Verifies zero backoff works
- `test_retry_with_options`: Verifies compatibility with @click.option
- `test_retry_invalid_attempts`: Validates attempts parameter
- `test_retry_invalid_backoff`: Validates backoff parameter
- `test_retry_default_parameters`: Verifies default behavior
- `test_retry_specific_exception_only`: Verifies exception filtering

## Novelty

Click 8.5.1 does not have a built-in retry decorator. Users must implement their own retry loops manually.
