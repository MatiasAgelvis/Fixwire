# Contributing

## License

FIXwire is licensed under the Apache License 2.0 (see `LICENSE`). By
submitting a contribution you agree that it is licensed under the same terms,
including the patent grant in Section 3.

## Developer Certificate of Origin

Sign off every commit to certify that you wrote the contribution or have the
right to submit it under the project license:

```sh
git commit -s -m "fix(...): ..."
```

The sign-off adds a `Signed-off-by:` trailer. The full text is at
<https://developercertificate.org/>. Never sign off on someone else's behalf.

## Before you open a pull request

```sh
uv run ruff check src tests examples
uv run mypy src
uv run pytest tests -q
```

- Add a test for new behavior; keep the existing AAA style.
- Keep the change small and focused; one concern per pull request.
- Update the docs when a knob, event, or protocol behavior changes.
