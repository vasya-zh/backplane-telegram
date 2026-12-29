# Getting started

[Overview](../README.md) · [User guide](guide.md)

## 1. Prepare your computer and bot

- Start [Backplane](https://backplaneworks.com/) and sign in to an agent. Keep this computer online.
- Install Git, Python 3.11+ and [pipx](https://pipx.pypa.io/).
- In Telegram, open [@BotFather](https://t.me/BotFather), create a dedicated bot with `/newbot` and disable groups with `/setjoingroups`. Keep the token private.

## 2. Install and start

```sh
git clone https://github.com/vasya-zh/backplane-telegram.git
cd backplane-telegram
pipx install .
backplane-telegram start
```

## 3. Pair your account

Only pair accounts you fully trust. Each can access all projects in your Hub. Telegram bot chats lack end-to-end encryption. [Security and recovery](../SECURITY.md)

1. Paste the token at the hidden prompt. Check the printed bot username.
2. Open the five-minute link and press **Start**, or send the displayed `/pair CODE` privately. Verify the requesting account on your computer and type `YES`.
3. Choose whether to start at login. When the terminal says **Ready**, send `/start` privately.

## 4. Try your first chat

Send `/new`, choose **Quick chats** and select an agent and model. Review the permissions, tap **Create** and send “Reply only with HELLO”.

## After setup

If you skipped automatic startup, run `backplane-telegram` to start the bridge again. The token stays in Windows Credential Manager, macOS Keychain or Linux Secret Service. If unavailable, you may opt into a hidden prompt at each launch.

Setup fills empty [profile fields](guide.md#bot-profile). To change only the profile later, use `backplane-telegram setup --profile`. To repeat full setup, stop the bridge and run `backplane-telegram setup`. This replaces the list of paired accounts.

## How it connects

```text
Telegram  ← HTTPS long polling →  Python bridge  ← loopback WS →  Backplane Hub
```

The bridge runs on the same computer as the Hub. No public port or webhook is required. If the first chat fails, run `backplane-telegram doctor` and check [troubleshooting](guide.md#troubleshooting-and-privacy).
