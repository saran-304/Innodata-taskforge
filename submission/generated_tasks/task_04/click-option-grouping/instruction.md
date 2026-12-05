# Group options into named help sections

The repository in `/app` is the Click command-line library (version 8.5.1, source in `/app/src/click`).
All options of a command are currently listed in a single `Options:` section of `--help`.
Add a `group` parameter to `click.Option` (and therefore to `@click.option`) that lists an option in
its own named help section.

```python
@click.command()
@click.option("--host", group="Network")
@click.option("--verbose", is_flag=True)
def cli(host, verbose): ...
```

## Required behaviour

1. `click.Option(..., group=None)` stores the value on the `group` attribute. Leading and trailing
   whitespace is stripped. A string that is empty after stripping raises `ValueError`; a non-string,
   non-`None` value raises `TypeError` whose message contains the word `string`.
2. In `--help`, options without a group (including `--help`) stay in the usual `Options:` section, which
   comes first.
3. Each distinct group gets its own section titled with the group name (`Network:`), rendered after the
   `Options:` section, in the order in which each group first appears among the command's parameters.
   Inside a section, options keep their declaration order and normal help formatting.
4. Hidden options are not shown, and a group whose options are all hidden produces no section.
5. For `click.Group`, the `Commands:` section still comes after all option sections.
6. Grouping changes help output only: parsing, defaults and callbacks are unaffected.
7. Do not change `to_info_dict()` output; commands without any grouped option render exactly as before.

## Constraints

- Standard library only; keep all existing Click behaviour and tests passing.
