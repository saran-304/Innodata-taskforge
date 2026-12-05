Implement a public man-page generation API for Click commands.

Add a new module, click.manpage, that provides:

    make_man_page(command, *, prog_name=None, section=1) -> str

Requirements:
1. Accept Click Command and Group instances.
2. Generate valid roff man-page output with NAME and SYNOPSIS sections.
3. Include command descriptions, arguments, and options when available.
4. Include visible subcommands for groups. Do not include hidden commands.
5. Escape roff-sensitive text safely, including backslashes, quotes, hyphens, and lines beginning with a period or apostrophe.
6. Support a custom program name and manual section numbers from 1 through 9.
7. Reject invalid command objects and invalid section numbers with clear exceptions.
8. Do not execute the command callback while generating the page.
9. Do not add third-party dependencies.
10. Preserve all existing Click behavior.

The implementation must work with the existing Click 8.5.1 codebase and its supported Python versions.
