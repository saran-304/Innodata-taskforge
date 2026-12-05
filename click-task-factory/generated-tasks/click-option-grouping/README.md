# Click Option Grouping

This task adds option grouping for help output to organize related options under headings.

## Feature

The `group` parameter in `@click.option()` allows options to be grouped together under a heading in the help output. Options with the same group name are rendered together under that heading. Options without a group appear under a default "Options" heading.

## Usage Example

```python
import click

@click.command()
@click.option('--host', group='Network')
@click.option('--port', type=int, group='Network')
@click.option('--user', group='Auth')
@click.option('--password', group='Auth')
@click.option('--verbose', is_flag=True)
def cli(host, port, user, password, verbose):
    """My application."""
    pass
```

## Implementation

- Added `group` parameter to Option class in `src/click/core.py`
- Added `group` parameter to `@click.option()` decorator
- Modified `Command.format_options()` to group options by group name
- Groups are rendered with headings in alphabetical order
- Ungrouped options appear under "Options" heading

## Tests

- `test_single_option_group`: Verifies single group rendering
- `test_multiple_option_groups`: Verifies multiple groups
- `test_ungrouped_options`: Verifies default behavior
- `test_mixed_grouped_and_ungrouped`: Verifies mixed usage
- `test_grouping_does_not_affect_parsing`: Verifies parsing unchanged
- `test_empty_group`: Verifies no groups works normally
- `test_group_with_default`: Verifies defaults work
- `test_group_order`: Verifies alphabetical ordering
- `test_group_with_arguments`: Verifies compatibility with arguments
- `test_group_preserves_help_text`: Verifies help text preserved

## Novelty

Click 8.5.1 has no built-in option grouping. Users must subclass HelpFormatter to achieve this.
