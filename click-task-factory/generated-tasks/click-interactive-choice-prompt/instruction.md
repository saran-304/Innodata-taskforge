Implement an interactive choice prompt function for Click.

Add `click.prompt_choice(message, choices, default=None)` that displays a list of choices and lets the user select using arrow keys or numbered input. Returns the selected value.

Requirements:
1. Display choices as a numbered list.
2. In TTY environments, support arrow key navigation (up/down to select, Enter to confirm).
3. In non-TTY environments, fall back to simple numbered input.
4. Validate that the user's selection is within the valid range.
5. Support a default value that is selected without prompting if user just presses Enter.
6. Preserve existing Click prompt behavior for other prompts.
7. Add tests for TTY and non-TTY modes, default selection, and invalid input handling.
8. Do not add third-party dependencies; use Python's standard library only.
