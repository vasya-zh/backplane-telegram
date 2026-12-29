# Security

### Current boundary

Linked machines are opt-in on the host. Enabling them extends every paired user's access to all current and future machines shared by the Hub. This includes sensitive project names, conversations, agent actions and decisions. Choose distinct machine names. Keep unrelated work and personal data in separate, unlinked Hubs with separate bots.

The bridge contacts its local Hub. Backplane handles links, account selection and provider fallback. An account label or machine selection is not an access boundary. The bridge checks machine marks and linked IDs before sending and refuses ambiguous destinations. Mirrored history can lag. After uncertain delivery check the destination before resending. The bridge stores per-machine selections and delivery checkpoints. Repeating setup returns to local mode.

The mascot is the Hub's shared main bot. Paired users can send it tasks with its existing tool permissions. The bridge checks its local thread before each send. A mascot request is an ordinary agent prompt and may trigger actions under the Hub's policy.

The /project wizard accepts one folder name and requires a one-use confirmation. It checks for a new path before calling the local Hub. The Hub can reuse an empty folder created concurrently. Use a trusted parent directory. The bridge verifies the returned project and requires approvals on the new chat before selecting it. Check /projects before retrying an uncertain creation.

Setup authorizes one Telegram account. Additional accounts require the local pair command. Every approved user can access all local Hub projects and threads, including other users' threads. Use a dedicated bot. Stop the bridge before pairing. Only one setup, pair or start process can hold the per-installation poll lock.

Pairing links and manual codes use the same single-use 192-bit secret. They expire after five minutes, including during local confirmation. A session closes after 20 failed attempts and ignores a sender after five failures. Protect the terminal and do not share screenshots. Verify the requesting account and type YES locally. Starting a new pairing session invalidates earlier codes.

The native credential vault stores the bot token under backplane-telegram and the numeric bot ID. No plaintext fallback is used. If the vault fails, the user may explicitly opt into a hidden prompt on every launch. SQLite stores IDs, authorization generations, storage mode, Hub home (optional in older installations), user selections, process status and delivery checkpoints. Message bodies, queue text and image bytes are never intentionally saved in this database. The data folder is backplane-telegram under LocalAppData on Windows, Application Support on macOS, or XDG_DATA_HOME (default ~/.local/share) on Linux. Removing the package does not clear these records. Revoke the bot token before retiring an installation.

Run `backplane-telegram revoke ID` to remove access. Requests, downloads and deliveries recheck the grant. Re-pairing issues a new grant. Already dispatched operations may still finish. Check active tasks in Backplane.

Only fresh private text and image updates from the same authorized sender and chat ID are accepted. Forwards, bot messages, edits and unsupported updates are ignored. Each user has one active prompt and up to three queued texts per machine. Queued texts expire after five minutes. The limits of ten messages and forty button presses per minute per user span all machines. Shared limit of 120 updates per minute. Update offsets are in memory. Messages predating startup or older than 60 seconds are ignored. Replies use plain text, inline controls and image documents. A local `/photo` request lets Telegram resize and compress JPEG and PNG replies for that turn. Avoid concurrent edits in the selected thread. The Hub idle check is not atomic.

Exact credential echoes are blocked in assistant output. Do not send secrets to agents. Generated content may reveal private project data or transformed secrets. Doctor prints private project and thread names. Do not share its raw output.

The client trusts the selected Hub home, its lock and its local port. An attacker controlling those files or impersonating a stopped Hub on that port could obtain the Bearer token. Restrict access to your account, use a running trusted Hub and never select an untrusted workspace. The client reads the existing token in memory, disables proxies and redirects and sends credentials only over loopback. A compromised local account is outside this boundary.

Smoke creates a chat with approvals and spends agent quota. Permissions determine what an agent can read, change or run. Review any requests in Backplane. No automatic approval or write retry is implemented.

### Inline controls

Only the intended authorized user in their private chat can use buttons on the original bot message. Random handles expire after five minutes, or two minutes for decisions. Buttons are consumed as a group before dispatch. Approval requires an exact match of the current thread, project, open request and options. When the Hub offers session access, a second confirmation can authorize further operations for that session. The Hub determines scope and duration. Single-choice agent questions require a second confirmation. Both taps recheck the original question, exact options, thread and expiry. The bridge never invents a Dismiss answer. Complex proposals stay on the desktop. The Hub handles the final decision. The history check and answer are separate operations.

Switching an agent requires confirmation. Paired users can select Hub-supported permissions up to full access for a chat. More permissive modes can allow commands without a prompt. A local command sets the default for new local chats for all paired users. A running task may outlive the bridge. Stop requests target a thread, not an individual turn.

### Attachments

Authorization precedes downloads. Use Telegram-hosted file paths only. Check declared and downloaded sizes, MIME and container signatures. This does not fully validate pixels or scan for malware. Original image metadata may include location. The bridge generates filenames and holds bytes in memory. Backplane and Telegram may retain copies.

Only assistant entry images exposed through the selected Hub subscription can trigger snapshot requests. Text and captions never become filesystem paths in the bridge. A permitted agent may still expose sensitive data through its output.

### Local diagnostics

Only `--debug-log` writes diagnostic files. The logs directory is under the bridge's data folder. Each JSON line records a local timestamp, run, event and selected metadata such as method, command, status, duration, size, error class or bridge source location. User and conversation identifiers are pseudonymized with a random per-run key. No raw SDK logs, error messages, prompts, answers, option labels, credentials, update bodies or attachments are written. Trace IDs correlate events within a request.

Review metadata before sharing. Timings and action names can still reveal activity. Files are local and never uploaded by the bridge. Only dated bridge logs older than the current 14-day window are removed at the next logged launch or date change. Once 16 MiB is reached for a day, further records may be skipped. Disabling logging or resetting the bridge leaves existing logs on disk.

### Restart and removal

A native user login job is opt-in. It runs the installed Python interpreter with fixed arguments and no tokens. Use a user-controlled installation directory. The process checks for newly available Hub sessions when needed. A bridge restart discards pending menus and queued text, then checks Hub history for unfinished responses. It may skip an uncertain delivery. Do not rely on exactly-once execution.

Run `stop` then `reset` before uninstalling to remove bridge credentials and configuration. This does not revoke the bot, remove Telegram messages or erase Hub history.

### Incident response

- Telegram processes and stores bot messages and attachments. Bot conversations lack end-to-end encryption. Use two-step verification and protect active sessions.
- A stolen bot token may allow interception or disruption. Stop the bridge, revoke via @BotFather /revoke, regenerate and run setup with the new token for the same bot. Re-pair any additional users.
- A stolen authorized account may grant remote access to the agent. Stop the bridge, terminate unknown Telegram sessions, revoke pairing locally, review Hub history and rotate exposed credentials before pairing again.

Report vulnerabilities privately to the repository owner via [GitHub private vulnerability reporting](https://github.com/vasya-zh/backplane-telegram/security/advisories/new) if available, otherwise through a private channel with the maintainer. Omit tokens, personal data and raw transcripts.
