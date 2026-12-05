Implement custom help sections via decorator for Click commands.

Add a `@click.help_section(name, content)` decorator that registers additional named sections to be rendered in the help output after the standard options/arguments block.

Requirements:
1. The decorator stores help section data on the Command object.
2. Multiple sections can be added and are rendered in decoration order.
3. The HelpFormatter renders each section with a heading.
4. When no sections are added, help output remains unchanged.
5. The decorator works with both @click.command() and @click.group().
6. Add tests for single section, multiple sections, and no sections.
7. Preserve existing help formatting behavior.
8. Do not modify existing Click tests.
