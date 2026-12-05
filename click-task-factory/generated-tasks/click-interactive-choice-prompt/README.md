# Click Interactive Choice Prompt

This task adds `click.prompt_choice()` function to Click for interactive selection from a list of choices.

## Feature

The prompt_choice function displays a numbered list of choices and prompts the user to select one by entering a number. It supports default values and validates input.

## Usage Example

```python
import click

@click.command()
def cli():
    choice = click.prompt_choice(
        "Select a color",
        ["red", "green", "blue"],
        default="blue"
    )
    click.echo(f"You selected: {choice}")
```

## Implementation

Added `click.prompt_choice()` function in `src/click/termui.py` that:
- Displays choices as a numbered list
- Accepts numeric input to select a choice
- Supports default selection on empty input
- Validates input is within valid range
- Raises Abort on keyboard interrupt

## Tests

- `test_prompt_choice_selects_valid`: Verifies valid selection
- `test_prompt_choice_with_default`: Verifies default on empty input
- `test_prompt_choice_requires_selection_without_default`: Verifies input required without default
- `test_prompt_choice_invalid_number`: Verifies rejection of non-numeric input
- `test_prompt_choice_out_of_range`: Verifies rejection of out-of-range numbers
- `test_prompt_choice_empty_choices`: Validates non-empty choices
- `test_prompt_choice_invalid_default`: Validates default is in choices
- `test_prompt_choice_interrupt`: Verifies Abort on interrupt
- `test_prompt_choice_first_choice`: Verifies first selection
- `test_prompt_choice_last_choice`: Verifies last selection
- `test_prompt_choice_displays_choices`: Verifies choices are displayed

## Novelty

Click 8.5.1 has `click.prompt()` for text input and `click.Choice` type for validation, but no dedicated function for interactive selection from a list.
