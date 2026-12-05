Implement option grouping for help output in Click.

Add a `group` parameter to `@click.option()` that allows options to be grouped together under a heading in the help output. Options with the same group name are rendered together under that heading. Options without a group appear under a default "Options" heading.

Requirements:
1. Add `group` parameter to @click.option() decorator.
2. Store the group name on each Option parameter.
3. Modify HelpFormatter or Command.format_options() to group options by their group.
4. Render each group with its heading.
5. Options not in any group appear under "Options" heading.
6. Grouping does not affect option parsing or validation.
7. Add tests for single group, multiple groups, and no groups.
8. Preserve existing Click behavior for commands without grouping.
