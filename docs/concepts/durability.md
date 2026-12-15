# Durability

A FIX session must survive a restart without reusing a sequence number the peer
has already seen, and must be able to replay messages it has sent. FIXwire
separates those into two seams: a **`SequenceStore`** and an **`Outbox`**. Both
default to in-memory and both have file-backed implementations.

## Session identity

Both stores are keyed by `SessionKey = (sender_comp_id, target_comp_id)` — our
SenderCompID and the peer's. One store instance is shared across every connection
a process serves; the key keeps sessions apart.

## `SequenceStore`

```python
class SequenceStore(Protocol):
    async def load(self, key: SessionKey) -> SequenceState | None: ...
    async def save(self, state: SequenceState) -> None: ...
    async def clear(self, key: SessionKey) -> None: ...
```

`SequenceState` is a frozen value with `sender_comp_id`, `target_comp_id`,
`outgoing`, and `incoming`. The live counters live in the session; the session
saves a new state after advancing them.

The contract is strict: an implementation **must not invent** a state. A corrupt
or foreign record surfaces as `SequenceStoreError` rather than a silent reset,
because a silent reset reuses sequence numbers the peer has already seen.

| Implementation | Behaviour |
|---|---|
| `InMemorySequenceStore` | Dict-backed; a new instance is a new session (default) |
| `FileSequenceStore` | One file per session identity; survives restart |

## `Outbox`

The outbox is the resend journal — and the write-ahead log the sequence numbers
are reconciled against.

```python
class Outbox(Protocol):
    async def append(self, key, seq, data) -> None: ...
    async def get_records(self, key, ...) -> ...: ...
    async def get_range(self, key, start, end) -> ...: ...
    async def prune(self, key, through) -> None: ...
    async def truncate(self, key, after) -> None: ...
    async def clear(self, key) -> None: ...
    async def count(self, key) -> int: ...
```

| Implementation | Behaviour |
|---|---|
| `InMemoryOutbox` | Bounded dict; retained for the session's life (default) |
| `FileOutbox` | Append-only journal per session; retained across restarts |

`append` is called **before** the bytes reach the wire, so a message that was sent
is always replayable. Retention is bounded by message count, floored at `2`.

## Configuration

In `[storage]`:

| Key | Meaning |
|---|---|
| `sequence_dir` | Directory for per-session sequence files. Unset keeps them in memory. |
| `outbox_dir` | Directory for per-session outbound journals. Unset keeps them in memory. |
| `outbox_max_messages` | Messages retained per session; at least `2` |
| `fsync` | Flush each write to disk; survives power loss at ~1 ms per message |

The two directories are independent. Unset means that state stays in memory, so a
restart begins at sequence 1 — correct for a demo, wrong for production.

With file-backed stores, sequence filenames are `Sender--Target` plus a suffix
(`.json`, `.outbox`). The name is sanitised, so the store also stamps the identity
**inside** the record and rejects a mismatch — two identities that collide on
filename fail loudly instead of sharing storage.

`fsync = true` when a power loss must not lose a sequence advance; without it a
process crash is still survived (atomic rename), but a machine failure is not.

See the [Persistence API reference](../api/persistence.md).
