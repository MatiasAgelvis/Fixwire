# Scope and boundaries

What belongs in the engine, what belongs in an application, and the rule that
decides. Written after a discussion about importing assumptions from a
previous FX price-distribution system: the engine should stay general.

## The rule

> A module that needs a **domain noun** — price, order book, instrument,
> position, allocation — is not core. A module that needs only **protocol
> nouns** — message, tag, group, session, transport, sequence — is.

## Three tiers

1. **Core** — `src/fixwire/`: protocol, session, transports, configuration,
   operability. No domain vocabulary, no HTTP API, no database.
2. **Extension points** — callbacks, the `FIXServer` hook, the group model,
   message builders, configuration. Seams, not behaviour.
3. **Applications and examples** — order managers, price stores, matching,
   REST endpoints. Free to be opinionated and domain-specific; **never
   imported by core**.

## Decisions

- **Probe HTTP is hand-written**, not a framework, and stays loopback-only.
  If it ever needs metrics, auth, TLS or parsed input, replace it rather than
  extend it. (See `docs/CONFIGURATION.md`.)
- **Market data consumption, price stores and REST belong to applications.**
  The FX pipeline that motivated this note — session → dispatcher → price
  store → REST — is an example built on the engine, not a component of it.
- **`market/`, `client/`, `api/` are reserved names, not a roadmap.** Nothing
  in V1.0 depends on them existing.
- **Repeating groups are core**, because they are FIX 4.4 structure, not
  domain logic. They are implemented for the definitions in `GROUP_DEFS`;
  extending that dictionary is contribution work, not architecture.
- **A venue is not in scope.** The engine is the session/gateway layer; a
  matching engine, clearing or settlement is a separate product
  (`MILESTONES.md`, *Beyond V1.0*).

## Signals that bias is creeping back

- Describing a **screen** or a refresh interval — that is the application.
- A new core module whose name is a domain noun.
- Several consecutive slices about one domain (market data, orders) rather
  than about protocol or operability.
- "In my previous system we…" as the *justification*, rather than as evidence
  about what bites in production.
