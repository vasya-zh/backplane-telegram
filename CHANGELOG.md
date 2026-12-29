# Changes

## 0.1.0b7

Setup fills empty Telegram profile fields. Use `setup --profile` on an existing installation or `setup --restore-avatar` to replace a custom photo.

## 0.1.0b6 · Continue after stopping

- Accept new prompts, queued work and settings after Backplane reports a stopped turn as failed. Pending input and archived threads remain blocked. Use /cancel to clear queued work before /stop.

## 0.1.0b5 · Questions and recovery

- Single-choice questions with descriptions now show buttons, option details and the selected description before confirmation. A changed description invalidates the previous choice.
- Test delivery across WebSocket disconnects, bridge restarts and Telegram polling failures. Check the installed wheel independently of the source tree.

## 0.1.0b4 · Linked computers

- Opt in locally with `machines enable`. Select a linked Backplane machine with /machines.
- Keep separate chat selections, settings, active tasks, queues and delivery checkpoints for each user and machine.
- Label replies and reject cross-machine replies, ambiguous routes and linked image uploads.

## 0.1.0b3 · Mascot names

- Show the main bot's Backplane name in the menu, chat header and status. Keep /mascot available after renaming.

## 0.1.0b2 · Local projects and mascot

- Create an empty local project with /project and confirm the folder before opening the first chat.
- Open the native Backplane mascot with /mascot and send follow-up messages in its shared thread.

## 0.1.0b1 · First beta candidate

- Pair a private Telegram account with a local Backplane Hub. Store the token in the system vault and optionally start at login.
- Select projects, threads, agents and models. Send text and images, queue prompts and stop a task.
- Review approvals and single-choice questions from Telegram. Use /status to recover a missed question.
- Diagnose delivery with optional daily logs and check the installed version with --version.
- New setups remember the selected Hub directory. Concurrent sends to the same conversation are blocked across paired accounts.

Tested with Hub 0.17.2. Complex questions still require the desktop. Delivery after a disconnect can be uncertain. Check the thread before retrying.
