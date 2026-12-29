# Backplane · data/1

### Linked machines · 0.17.2

Use the [machine switcher](https://github.com/BackplaneWorks/Backplane/blob/v0.17.2/docs/PHONE-DATA.md#your-machines-on-a-phone-nativehostsrcdatamachinesrs-the-decisions-are-the-hubs-pure-and-tested-the-apps-draw) from projects.list. Exclude the empty All key. The Hub may interpret an unknown filter as All. Check the returned mark and qualified thread ID even when a machine filter was supplied.

Merged projects can have a local display ID and a linked newOn target. For a new linked chat, use thread.picker with the link as on and thread.create with the qualified project. Re-read the mirror to verify approval mode. Track text replies by message ID in thread.entries because a short turn can end between mirror refreshes. The bridge never copies provider credentials.

Source audit of [main, 0.17.3](https://github.com/BackplaneWorks/Backplane/tree/5fa808d159ed93c138dd24b7cc15eb13bf879a8e) and [v0.17.2](https://github.com/BackplaneWorks/Backplane/tree/78bbeb5959e2e8b384a037d3cb0e093ab8427797). Live Hub reports 0.17.2, no commit in hello. Do not equate the tag with a binary hash.

[Phone contract][spec] · [iOS][ios] (843, 1864–1951, 2090) · [Android][android] (365, 512, 2033, 2583).
References below use native/host/src on main. M = [data/mod.rs][m], E = [data/ext.rs][e].

| Feature | Request | Result | Push | Source / limits |
|---|---|---|---|---|
| Local discovery | BACKPLANE_HOME or explicit home, hub.lock | pid port flock | — | main.rs 81–98, token file in same home. Loopback only |
| Auth | GET /client/capabilities or WS /ws?data=1&enc=json with Bearer, X-Backplane-Client native | data.proto or hello with proto, version, epoch, features | hb | hub.rs 253, Android 365, 630. Use WS hello directly, no token in URL |
| Projects | projects.list {limit?, before?} | projects[], next | project | M 2019, merged links possible |
| Threads | threads.list {project, limit?, before?, archived?} | threads[], next | thread | M 2066, archived excluded by default |
| State and history | thread.entries {thread, limit?, before?} | thread including provider/model/effort/runtime/state, entries[], next | — | M 386, 2165. Newest page, oldest first inside |
| Agents and models | models.list {} | models keyed by provider, rows value/label/ok/why | — | E 386, feature models. Empty catalog does not prove availability |
| Choices | thread.picker {thread?} or {provider?, model?, effort?, runtime?} | picker.sections[] with action and choices[] (value, label, ok, on, why) | — | E 35–63, 423. Feature picker. Refresh per selection, omit disabled rows and absent effort |
| Change | thread.pick {thread, action, value} | thread | thread | E 192, 433. Provider between turns only. Runtime controls permissions. Never auto-select |
| Create | thread.create {project,title?,provider?,model?,effort?,permission:"ask"} | thread | thread | M 2197. Use permission="ask" and an explicit runtime for a non-default mode. Never map Auto to permission="auto", which grants full access. Check thread.picker for the active runtime if thread.entries returns an empty value. sidebar.rs 30 project chats (feature chats) is project-free |
| Updates | subscribe {topic:"thread", thread} or {topic:"lists"}, unsubscribe {sub} | sub on subscribe | d with sub, k and payload | [spec] lines 63–76. Reconnect by reading history and deduplicating entry IDs. No guaranteed replay |
| Prompt | message.send {thread,text,clientId} | entry | entry, turn | M 1280–1394, 2244. Use unique ID per send, at most 64 safe characters. Deduplication in 0.17.2 is memory scoped. Busy sends may steer |
| Assistant | thread subscription | entry.kind assistant, text, id | entry {thread,entry}, turn {thread,state} | M 2524 and [spec]. Skip live, agentOnly, tools. A block can precede completion |
| Pictures | message.send also accepts attachments [{name,mime,data}] (base64). message.image {entry,path} | mime,data | entry.images | M 1398–1410, 2244–46, iOS 1951. Only paths from that entry, no filesystem access. Linked send text only |
| Approval | ask.answer {ask,answer} | {} | entry.kind ask with ask.id/state/question/options | M 2247. Questions also use asks. Validate open ID and exact option before answering |
| Interrupt | turn.interrupt {thread} | {} | turn | M 2277. Thread scoped, no specific turn ID |

JSON text requests use `{"id":1,"m":"projects.list","p":{}}`. Match numeric id on t=reply, ok=true and result, or ok=false and error. Events may precede replies. Reject other protocols. Unknown features and missing options grant no permissions. The bridge has no atomic idle-only send or durable exactly-once guarantee. Do not retry ambiguous writes.

[spec]: https://github.com/BackplaneWorks/Backplane/blob/5fa808d159ed93c138dd24b7cc15eb13bf879a8e/docs/PHONE-DATA.md
[m]: https://github.com/BackplaneWorks/Backplane/blob/5fa808d159ed93c138dd24b7cc15eb13bf879a8e/native/host/src/data/mod.rs
[e]: https://github.com/BackplaneWorks/Backplane/blob/5fa808d159ed93c138dd24b7cc15eb13bf879a8e/native/host/src/data/ext.rs
[ios]: https://github.com/BackplaneWorks/Backplane/blob/5fa808d159ed93c138dd24b7cc15eb13bf879a8e/mobile/ios/Backplane/DataClient.swift
[android]: https://github.com/BackplaneWorks/Backplane/blob/5fa808d159ed93c138dd24b7cc15eb13bf879a8e/mobile/android/app/src/main/java/dev/backplane/mobile/DataClient.kt


### Stage 3 · image transfer

[Hub v0.17.2 data/mod.rs](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/native/host/src/data/mod.rs#L1011-L1035) limits inline attachments to four, 8 MiB each. Main allows eight. Use the common limit plus 24 MiB total to stay below the 40 MiB JSON frame cap after base64. Feature `images` permits upload including empty text. For feature `replyImages`, call `message.image` on each exact path from the posted assistant entry with its ID (v0.17.2 lines 1068–1095, 1467). Response includes mime, data and optionally bytes. Receive ceiling 12 MiB for one base64 image. No URL, file-link or text-path fallback. Verified live on 0.17.2 with a PNG and Codex.


### Stage 4 · controls

[v0.17.2 picker](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/native/host/src/data/ext.rs#L82) uses supplied values as overrides. Validate each choice against its parent selection before creation. On existing threads use thread.pick and re-read thread.entries. Verified effort change on a new Quick Chat. Filter local lists with machine="@here".

[Approval mapping](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/native/host/src/data/mod.rs#L528-L594) supplies ask.kind, state, question, options and optional proposal. For approval requests offer only explicit accept/decline/session options. Session requires a separate confirmation. Check the latest thread.entries for the full open ask before ask.answer. The RPC takes an ask ID and answer only. The client enforces project, thread, owner and button binding.


### Post-turn questions · 0.17.2

[Snapshot guard](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/native/host/src/agents/snapguard.rs#L395-L403) emits AskOpened with kind input. The two options carry their display strings as IDs on data/1. Forward only a returned ID after confirmation. Never infer a negative answer from dismissal. [Newest thread.entries page](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/native/host/src/data/mod.rs#L879-L884) includes open asks even with limit 1. Check after turn idle because post-turn guard questions may outlive the stream.

### Mascot and local projects · 0.17.2

Feature bots exposes [bots.list](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/docs/PHONE-DATA.md). Select the single local uber row and verify thread.entries. The main bot has an empty project ID. Use the existing thread subscription, message.send and delivery journal.

Feature commands exposes [composer.run](https://github.com/BackplaneWorks/Backplane/blob/78bbeb5959e2e8b384a037d3cb0e093ab8427797/native/host/src/data/ext.rs). Pass a known local thread and a quoted /project path with no prompt. Only a made result with a fresh thread is accepted. Verify projects.list root and set approval-required via thread.pick before switching.
