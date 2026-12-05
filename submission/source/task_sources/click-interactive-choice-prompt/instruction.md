# Add `click.prompt_choice`, a numbered selection prompt

The repository in `/app` is the Click command-line library (version 8.5.1, source in `/app/src/click`).
Add a public function `click.prompt_choice` (defined in `click/termui.py` and exported from `click`)
that shows a numbered menu and returns the entry the user picks.

## Signature

`prompt_choice(text, choices, default=None, err=False) -> str`

## Required behaviour

1. Print every choice on its own line, numbered from 1, in exactly this format: two spaces, the number,
   `)`, a space and the choice, e.g. `"  1) apple"`. The menu is printed once, before the first prompt.
2. Then prompt with `text` using Click's normal prompt formatting (`"Pick a fruit: "`). When `default`
   is given, its **number** is shown as the prompt default: `"Pick a fruit [3]: "`.
3. The answer may be a number (1 … len(choices)) or the exact text of a choice; surrounding whitespace
   is ignored. Exact text takes precedence over numbers.
4. An invalid answer prints a line starting with `Error:` and asks again. For an out-of-range number the
   message contains `between 1 and N`; for unknown text the message contains the entered text.
5. An empty answer returns `default` when it is set; otherwise the prompt is simply repeated.
6. End of input or Ctrl+C raises `click.Abort` (so a command prints `Aborted!` and exits with code 1).
7. `err=True` writes the menu and the prompt to stderr instead of stdout.
8. Argument validation before anything is printed: `choices` must be a non-string sequence of strings
   (`TypeError` otherwise), non-empty and without duplicates (`ValueError`); `default` must be one of the
   choices (`ValueError`).

## Constraints

- Build on the existing `click.prompt` machinery; standard library only.
- Keep all existing Click behaviour and tests passing.
