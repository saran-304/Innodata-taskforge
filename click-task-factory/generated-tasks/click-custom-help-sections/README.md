# Click Custom Help Sections

This task adds a `@click.help_section()` decorator for adding custom sections to command help output.

## Feature

The help_section decorator allows CLI authors to add additional informational blocks (e.g., "Examples", "Environment Variables") that are rendered in the help output after the options section.

## Usage Example

```python
import click

@click.command()
@click.option('--verbose', is_flag=True)
@click.help_section('Examples', 'myapp run --verbose')
@click.help_section('Environment', 'API_KEY=secret')
def cli(verbose):
    """My application."""
    pass
```

## Implementation

- Added `@click.help_section(name, content)` decorator in `src/click/decorators.py`
- Added `_help_sections` attribute to Command class in `src/click/core.py`
- Added `format_custom_sections()` method to Command class
- Integrated into `format_help()` to render sections after options

## Tests

- `test_single_help_section`: Verifies single section rendering
- `test_multiple_help_sections`: Verifies multiple sections in order
- `test_no_help_sections`: Verifies normal behavior without sections
- `test_help_section_with_group`: Verifies compatibility with groups
- `test_help_section_content_wrapping`: Verifies text wrapping
- `test_help_section_before_options`: Verifies section placement
- `test_help_section_with_multiline_content`: Verifies multiline content
- `test_help_section_preserves_epilog`: Verifies epilog still works

## Novelty

Click 8.5.1 has `epilog` for trailing text, but no decorator for adding multiple named custom sections in the middle of help output.
