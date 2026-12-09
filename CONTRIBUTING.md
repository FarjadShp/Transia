# Contributing

Thanks for your interest in Transia!

## Bug reports

Please include:

- Transia version or Git commit.
- Windows version and whether Python is being used or the packaged build.
- Steps to reproduce the issue and the expected/actual result.
- Relevant `transia.log` or `crash.log` excerpts, after removing API keys, personal information, and other secrets.

## Changes

- Keep changes focused and explain the user-visible effect.
- Add or update tests when practical.
- Run the test suite before opening a pull request:

  ```powershell
  python -m pytest -q tests
  ```

- Do not commit virtual environments, build output, logs, local settings, or API keys.

## Pull requests

Describe the problem, the solution, and how it was tested. Mention any platform or hardware limitations.
