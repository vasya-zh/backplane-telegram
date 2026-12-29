# Contributing

Please reproduce bugs in a disposable chat. Include the OS, bridge and Hub versions, steps, expected behavior and actual result. Remove identifying details. Keep raw logs and doctor output private. Follow [SECURITY.md](SECURITY.md) for security issues.

### Local tests

Activate a fresh Python 3.11+ virtual environment in the checkout.

```sh
python -m pip install .
python -m pip check
python -m unittest discover -s tests -v
python -I -m backplane_telegram --version
```

Tests use fixtures and temporary storage. No bot token or running Hub is required. Add a regression test with each fix. Never use live credentials in fixtures.

The wire tests run an ephemeral loopback WebSocket server and the real Telegram SDK with in-memory HTTP responses. The package job repeats the suite with Python isolated from the checkout.

### Optional Hub test

Set `BRIDGE_TEST_HUB` to the absolute path of a trusted Backplane Hub executable, then run `python -m unittest discover -s tests -p live_hub.py -v`. The test starts a temporary local Hub twice, checks that a question closed on startup has no active Telegram buttons, and creates a project under a temporary directory. It uses no existing workspace or Telegram connection.

### Manual checks

Use a dedicated bot, a test account and a disposable Hub workspace. Stop any other poller for that bot.

- Pair locally, restart and verify that an unpaired account cannot trigger a request.
- Create a chat, send text and an image, and check that each arrives once.
- Open a waiting question via /status. Confirm a harmless choice and check that stale buttons are rejected.
- Restart during a request. Check the original thread for duplicates.
- Verify login startup and removal. Check that logs appear only after enabling diagnostics and contain no message text.
