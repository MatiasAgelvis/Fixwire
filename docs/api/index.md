# API reference

This reference is generated directly from the package's docstrings, so it matches
the code by construction. Each page renders every public module, class, and
function with its signature and source.

Start with the layer you are working in:

| Page | Covers |
|---|---|
| [Core](core.md) | Messages, parser, factory, session state machine, tags, groups, sequence/outbox interfaces |
| [Runtime](runtime.md) | The runner, the server, health, shutdown, logging |
| [Transports](transport.md) | The `Transport` protocol and TCP, WebSocket, TLS, security, in-memory |
| [Persistence](persistence.md) | File-backed sequence store and outbox |
| [Configuration and CLI](config.md) | Operator models, loaders, and the command-line interface |

For the narrative — *why* these pieces are shaped this way — read
[Concepts](../concepts/index.md) first.
