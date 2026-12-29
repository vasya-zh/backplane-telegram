# Backplane Telegram

[![Tests](https://github.com/vasya-zh/backplane-telegram/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/vasya-zh/backplane-telegram/actions/workflows/test.yml) · Python 3.11+ · [MIT License](LICENSE)

**Your bot. Your machine. Your [Backplane](https://backplaneworks.com/) agents.**

An independent, self-hosted **beta** bridge for text, images, agent settings and approvals. No public ports, developer relay or telemetry.

```text
Telegram  ← HTTPS long polling →  Python bridge  ← loopback WS →  Backplane Hub
          getUpdates                             data/1
```

> **Pair only accounts you fully trust.** Each can access all projects in your Hub. Telegram bot chats lack end-to-end encryption. [Security and recovery](SECURITY.md)

### First launch

Start Backplane. Create your own bot with [@BotFather](https://t.me/BotFather) using `/newbot` and disable groups via `/setjoingroups`. Use Python 3.11+ and [pipx](https://pipx.pypa.io/).

```sh
git clone https://github.com/vasya-zh/backplane-telegram.git
cd backplane-telegram
pipx install .
backplane-telegram start
```

1. Paste the token at the hidden prompt. Check the printed bot username.
2. Open the five-minute link and press **Start**, or send the displayed `/pair CODE` privately. Verify the requesting account on your computer and type `YES`.
3. Choose whether to start at login. When the terminal says **Ready**, send `/start` privately. Try `/new` → Quick chats → select an agent and model → Create → “Reply only with HELLO”.

Next time, run `backplane-telegram` with no arguments. Use `setup` to repeat configuration explicitly. The token stays in Windows Credential Manager, macOS Keychain or Linux Secret Service. If unavailable, you may opt into a hidden prompt at each launch.

### Bot profile

After pairing, setup fills an empty avatar, About and description. Existing values are preserved. Normal restarts leave the profile alone.

- Run `backplane-telegram setup --profile` to fill missing fields on an existing bot.
- Run `backplane-telegram setup --restore-avatar` to replace the current photo with the Backplane icon.

Both commands work while the bridge runs and keep all paired accounts. The [Backplane icon](https://github.com/BackplaneWorks/Backplane/blob/659ee73675ea6f25560d2afa010756818c24ccb2/assets/icon/backplane-512.png) is converted to JPEG for Telegram. Copyright (c) 2026 i2cjak, [MIT](LICENSE-Backplane). This bridge is independent of BackplaneWorks.

### From your phone

| Telegram | Action |
| --- | --- |
| /start · /help | Open the inline menu |
| /machines | Choose the local Hub or a computer linked in Backplane |
| /projects · /threads | Choose a local project and existing conversation |
| /project Sensor Board | Preview a new local folder and confirm creation with an empty first chat |
| /mascot | Talk to the Hub's shared main bot. Return via /projects |
| /new | Project → provider → model → reasoning if available → confirm |
| /agent · /model · /effort | Change settings between turns. Agent handoff asks first |
| /settings · /permissions | Inspect live settings or require approvals |
| /status · /stop | Read current state or interrupt this thread |
| /queue text · /cancel | Queue text explicitly or cancel all waiting prompts |

**New project** asks for a folder name. Reply to that message or use `/project Sensor Board`. The bridge uses `~/Documents/GitHub` if present, otherwise `~/Backplane Projects`. Confirm the folder, then choose /agent or send the first task. This creates a local project only. If no chat or mascot is available, the preview also mentions an empty Quick Chat.

**🐈 + name** opens the main bot already configured in Backplane. Use /start to refresh its name, or /mascot to open it directly. Ask it to plan a project in your own words. Its actions depend on its tools and permissions. The shared conversation stays selected until you change chats.

Send a photo with an optional caption or choose **File** for original quality. JPEG, PNG, GIF and WebP image documents are supported. Albums allow four items, 8 MiB each and 24 MiB combined. Late arrivals can be missed. Replies include up to four Hub-provided image snapshots as documents.

Approvals and single-choice questions appear when you select a waiting thread, open /status or receive a live request. The bridge checks the selected idle conversation every 15 seconds for late questions. Choices such as restoring a snapshot require a second confirmation. Buttons expire after two minutes. Use /status to refresh. Handle free text and complex requests on the computer. Busy prompts are refused unless queued explicitly. Up to three waiting texts stay in memory for five minutes and run only in their original conversation. Switching away pauses the queue. Restarting clears it.

### Linked machines · optional

Use `/cancel` before `/stop` to clear the selected machine's queue and interrupt its active task. Stopping alone leaves explicitly queued prompts scheduled, including when Backplane marks the stopped turn as failed.

The bridge starts in local mode. To share access across **trusted** computers, link them in Backplane under **Settings → Machines**. Run one bridge with one bot token on the computer that will stay online. All paired Telegram users can reach the linked machines in this mode.

```sh
backplane-telegram stop
backplane-telegram machines enable
backplane-telegram start
```

Open **Machines** or send `/machines`. Select a computer, then use `/projects` or `/new`. The green indicator means the Hub sees that computer online. Each machine remembers its own conversation and settings. Active tasks and their queues continue when you switch machines. Each reply names its source. Switch back to answer a pending question with `/status`. New messages go to the selected computer.

Linked chats support text. Images, Quick Chats and creating project folders are local. A linked mascot appears only when the Hub identifies it as the main bot on that computer. Agent accounts are managed in Backplane on each computer. For separate work and personal trust boundaries, use independent Hubs with separate bot tokens and keep linking disabled.

The setting survives login launches. Stop the bridge and use `backplane-telegram machines disable` to return to local mode, then restart. This leaves Backplane's own links intact.

### Local controls

Prefix each command with `backplane-telegram`. Run management commands in another terminal.

| Command | Purpose |
| --- | --- |
| start · status · stop | Run in foreground, check or stop the local process. Agent tasks may continue |
| doctor | Diagnose Telegram, credential storage, Hub, agents and models |
| setup · pair | Stop first. Reconfigure one owner or add another fully trusted user |
| users · revoke ID | List authorized IDs or revoke access immediately |
| autostart enable · disable · status | Manage the user login job on Windows, macOS or Linux |
| reset | After stopping, confirm removal of bridge state, saved token and managed login job |

Autostart takes effect on the next login. Keep the installation in place. To uninstall, run `backplane-telegram stop`, optionally `backplane-telegram reset`, then `pipx uninstall backplane-telegram`. Without reset, disable autostart first. Backplane projects stay intact.

### Optional diagnostics

Run `backplane-telegram start --debug-log` for one session. For login launches, use `backplane-telegram autostart enable --debug-log`. Repeat the latter without the flag to turn logging off for future launches. Restart the bridge to apply a changed login job.

The logs directory is created only on a flagged launch. Each local day appends to `bridge-YYYY-MM-DD.jsonl` inside the [app data folder](SECURITY.md#local-diagnostics) under `logs`. Windows shortcut: `%LOCALAPPDATA%\backplane-telegram\logs`. Filter by `trace` to follow an update. A 14-day window and a 16 MiB daily ceiling limit disk use.

### Troubleshooting and privacy

- Tested against Hub **0.17.2**. The Hub supplies enabled agents, models and reasoning choices. Empty choices use provider defaults. [Protocol](BACKPLANE_API.md) · [Changes](CHANGELOG.md)
- For a custom workspace run `backplane-telegram --home "TRUSTED_HUB_FOLDER" setup`. Use the folder containing hub.lock and token.
- On delivery uncertainty inspect Backplane before retrying. The bridge checks recent history and never automatically repeats a prompt. It does not mirror desktop activity.
- For bug reports include `backplane-telegram --version` and [sanitized reproduction steps](CONTRIBUTING.md).
