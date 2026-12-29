# User guide

[Overview](../README.md) · [Getting started](getting-started.md) · [Images](#images) · [Permissions](#permissions) · [Approvals](#questions-and-approvals) · [Linked machines](#linked-machines) · [Local controls](#local-controls) · [Diagnostics](#optional-diagnostics)

## From your phone

| Telegram | Action |
| --- | --- |
| /start · /help | Open the inline menu |
| /machines | Choose the local Hub or a computer linked in Backplane |
| /projects · /threads | Choose a local project and existing conversation |
| /project Sensor Board | Preview a new local folder and confirm creation with an empty first chat |
| /mascot | Talk to the Hub's shared main bot. Return via /projects |
| /new | Project → provider → model → reasoning if available → permissions → confirm |
| /agent · /model · /effort | Change settings between turns. Agent handoff asks first |
| /settings · /permissions | Review settings or change permissions between turns |
| /photo prompt | Request large photo previews for this reply on the local machine |
| /status · /stop | Read current state or interrupt this thread |
| /queue text · /cancel | Queue text explicitly or cancel all waiting prompts |

**New project** asks for a folder name. Reply to that message or use `/project Sensor Board`. The bridge uses `~/Documents/GitHub` if present, otherwise `~/Backplane Projects`. Confirm the folder, then choose /agent or send the first task. This creates a local project only. If no chat or mascot is available, the preview also mentions an empty Quick Chat.

**The mascot button** opens the main bot already configured in Backplane. Use /start to refresh its name, or /mascot to open it directly. Ask it to plan a project in your own words. Its actions depend on its tools and permissions. The shared conversation stays selected until you change chats.

## Images

Send a photo with an optional caption or choose **File** for original quality. JPEG, PNG, GIF and WebP image documents are supported. Albums allow four items, 8 MiB each and 24 MiB combined. Late arrivals can be missed. The bridge can return up to four images that Backplane attaches to a reply. By default they arrive as files at original quality.

For large previews, start a local message or image caption with `/photo`. PNG and JPEG images from the same reply appear together in one Telegram album with a shared caption. Longer text arrives separately. Telegram controls the layout and may resize and compress images. The next request goes back to files. GIF, WebP and photos rejected by Telegram are sent as files.

For example, try this in a local project with multiple board layouts.

> /photo Compare the four preamp layouts. Show a 2×2 overview and a separate table of trace lengths, vias and DRC errors.

[Usage examples in Telegram](../README.md#usage-examples)

## Permissions

- **New chat** shows the available modes before you choose **Create**. Select a different mode to override the default for that chat.
- **Existing chat** uses `/permissions` between turns. Confirm the change if the selected mode may allow actions without a prompt.
- **Local default** is under `/settings` → **New chat default**. Choose a mode and run the displayed command on the bridge computer to apply it for all paired users. Run `backplane-telegram permissions` to check the current default.

| Mode | Local command argument | Behavior |
| --- | --- | --- |
| Approval required | `approval-required` | Starts with explicit approvals. This is the installation default. |
| Auto-accept edits | `auto-accept-edits` | Allows edits automatically. Commands can still need review. |
| Auto | `auto` | The agent decides when to request approval. |
| Full access | `full-access` | Can run commands and change files without asking. |

The default applies to local `/new` and **New here** chats when the Hub offers the selected mode. Existing conversations keep their own settings. Linked machines and the first chat created by `/project` start with approval required. Full setup resets the default.

## Questions and approvals

**Allow** applies once. **Allow Read for this session** (or the corresponding tool name) appears when Backplane offers session access. A grant for Bash does not cover Read. Requests that were already open may still require individual decisions. The chat's permission mode stays unchanged. **Decline** rejects the request.

Approvals and single-choice questions appear when you select a waiting thread, open /status or receive a live request. The bridge checks the selected idle conversation every 15 seconds for late questions. Choices such as restoring a snapshot require a second confirmation. For a long command, choose **Review full request** and read each page before allowing it. You can decline immediately. Requests over 17,000 characters require desktop review. Buttons expire after two minutes. Use /status to refresh. Handle free text and complex requests on the computer.

## Queue and stop

Busy prompts are refused unless queued explicitly. Up to three waiting texts stay in memory for five minutes and run only in their original conversation. Switching away pauses the queue. Restarting clears it.

Use `/cancel` before `/stop` to clear the selected machine's queue and interrupt its active task. Stopping alone leaves explicitly queued prompts scheduled, including when Backplane marks the stopped turn as failed.

## Linked machines

The bridge starts in local mode. To share access across **trusted** computers, link them in Backplane under **Settings → Machines**. Run one bridge with one bot token on the computer that will stay online. All paired Telegram users can reach the linked machines in this mode.

```sh
backplane-telegram stop
backplane-telegram machines enable
backplane-telegram start
```

Open **Machines** or send `/machines`. Select a computer, then use `/projects` or `/new`. The green indicator means the Hub sees that computer online. Each machine remembers its own conversation and settings. Active tasks and their queues continue when you switch machines. Each reply names its source. Switch back to answer a pending question with `/status`. New messages go to the selected computer.

Linked chats support text. Images, Quick Chats and creating project folders are local. A linked mascot appears only when the Hub identifies it as the main bot on that computer. Agent accounts are managed in Backplane on each computer. For separate work and personal trust boundaries, use independent Hubs with separate bot tokens and keep linking disabled.

The setting survives login launches. Stop the bridge and use `backplane-telegram machines disable` to return to local mode, then restart. This leaves Backplane's own links intact.

## Bot profile

After pairing, setup fills an empty avatar, About and description. Existing values are preserved. Normal restarts leave the profile alone.

- Run `backplane-telegram setup --profile` to fill missing fields on an existing bot.
- Run `backplane-telegram setup --restore-avatar` to replace the current photo with the Backplane icon.

Both commands work while the bridge runs and keep all paired accounts. The [Backplane icon](https://github.com/BackplaneWorks/Backplane/blob/659ee73675ea6f25560d2afa010756818c24ccb2/assets/icon/backplane-512.png) is converted to JPEG for Telegram. Copyright (c) 2026 i2cjak, [MIT](../LICENSE-Backplane). This bridge is independent of BackplaneWorks.

## Local controls

Prefix each command with `backplane-telegram`. Run management commands in another terminal.

| Command | Purpose |
| --- | --- |
| start · status · stop | Run in foreground, check or stop the local process. Agent tasks may continue |
| doctor | Diagnose Telegram, credential storage, Hub, agents and models |
| permissions [mode] | Check or set the [default for new local chats](#permissions) |
| setup · pair | Stop first. Reconfigure one owner or add another fully trusted user |
| users · revoke ID | List authorized IDs or revoke access immediately |
| autostart enable · disable · status | Manage the user login job on Windows, macOS or Linux |
| reset | After stopping, confirm removal of bridge state, saved token and managed login job |

Autostart takes effect on the next login. Keep the installation in place. To uninstall, run `backplane-telegram stop`, optionally `backplane-telegram reset`, then `pipx uninstall backplane-telegram`. Without reset, disable autostart first. Backplane projects stay intact.

## Optional diagnostics

Run `backplane-telegram start --debug-log` for one session. For login launches, use `backplane-telegram autostart enable --debug-log`. Repeat the latter without the flag to turn logging off for future launches. Restart the bridge to apply a changed login job.

The logs directory is created only on a flagged launch. Each local day appends to `bridge-YYYY-MM-DD.jsonl` inside the [app data folder](../SECURITY.md#local-diagnostics) under `logs`. Windows shortcut: `%LOCALAPPDATA%\backplane-telegram\logs`. Filter by `trace` to follow an update. A 14-day window and a 16 MiB daily ceiling limit disk use.

## Troubleshooting and privacy

- Tested against Hub **0.17.2**. The Hub supplies enabled agents, models and reasoning choices. Empty choices use provider defaults. [Protocol](../BACKPLANE_API.md) · [Changes](../CHANGELOG.md)
- For a custom workspace run `backplane-telegram --home "TRUSTED_HUB_FOLDER" setup`. Use the folder containing hub.lock and token.
- On delivery uncertainty inspect Backplane before retrying. The bridge checks recent history and never automatically repeats a prompt. It does not mirror desktop activity.
- For bug reports include `backplane-telegram --version` and [sanitized reproduction steps](../CONTRIBUTING.md).
