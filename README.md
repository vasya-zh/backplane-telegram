# Backplane Telegram

Backplane Telegram is a Python bridge between a private Telegram bot and [Backplane](https://backplaneworks.com/) Hub. It runs on the same computer as the Hub and forwards messages between Telegram and the selected Backplane conversation.

[Getting started](docs/getting-started.md) · [User guide](docs/guide.md) · [Security](SECURITY.md)

## Supported actions

- Open an existing conversation, create a local project or chat with the Backplane mascot.
- Select an agent, model, reasoning level and permission mode.
- Send text and images, answer questions and respond to [approval requests](docs/guide.md#questions-and-approvals).
- Queue a follow-up message or stop a running task.
- Switch between the local Hub and [linked computers](docs/guide.md#linked-machines). Linked chats support text only.

> Each paired account can access all projects in the Hub. Telegram bot chats lack end-to-end encryption.

## Usage examples

These screenshots show two requests in the same Backplane project. The [`/photo` command](docs/guide.md#images) groups images from a reply into a Telegram album with a shared caption. By default, the bot sends images as files.

| Comparison of four preamp layouts | Routing changes on a copy of layout C |
| :---: | :---: |
| <a href="docs/screenshots/compare-layouts.png"><img src="docs/screenshots/compare-layouts.png" width="360" alt="Telegram comparison of four preamp layouts. Variant C has the shortest amplifier input traces and two design rule errors."></a> | <a href="docs/screenshots/improve-routing.png"><img src="docs/screenshots/improve-routing.png" width="360" alt="Routing on a copy of variant C. Design rule errors fall from two to zero and trace length drops from 167.0 to 139.4 mm."></a> |

## Documentation

[Telegram commands](docs/guide.md#from-your-phone) · [Local controls](docs/guide.md#local-controls) · [Troubleshooting](docs/guide.md#troubleshooting-and-privacy)

[Hub protocol](BACKPLANE_API.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

Independent beta · Python 3.11+ · [MIT](LICENSE) · [Backplane icon credits](docs/guide.md#bot-profile)
