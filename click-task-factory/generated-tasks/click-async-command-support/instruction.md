Implement support for asynchronous Click command callbacks.

When a command callback returns an awaitable, Click must execute it and return its resolved result. Use Python's standard library; do not add dependencies.

Requirements:
1. Async command callbacks must execute when invoked through CliRunner.
2. The resolved callback result must be returned.
3. Existing synchronous callbacks must continue to work.
4. Preserve existing Click context and parameter behavior.
5. Support Python 3.10 and newer.
6. Add tests for asynchronous execution, return values, and synchronous compatibility.
