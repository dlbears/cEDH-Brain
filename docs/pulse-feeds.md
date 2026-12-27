# Pulse result feeds

Pulse refreshes authorized tournament results in 48-hour batches. The committed
`tournaments.duckdb` archive stays dated until a successful staged publish. Opening
the local page is not a network trigger. `scripts/pulse.py tick` only checks local
deadlines; feeds are contacted when a batch is due.

Supported adapters in this stage:

| Adapter | Access | Each 48-hour batch | Permitted use |
|---|---|---|---|
| TopDeck.gg Tournaments v2 | Owner-authorized API key in `TOPDECK_API_KEY` or `~/.config/cedh-brain/secrets.env` | Discover completed EDH events with `participantMin=32`, then fetch new or changed TIDs for public lists, corrections and identifiable top-cut rounds | Public event data only, with visible [TopDeck.gg](https://topdeck.gg) credit. No staff view, contact fields, Discord IDs, player dossiers or identity matching. Search requests stay at least 13 seconds apart. A `429` waits the full `Retry-After`, including a daily quota reset. Denial stops the adapter. |
| EDHTop16 GraphQL | Existing approved bearer path in `EDHTOP16_API_TOKEN` when that credential is present and authorized | Reconcile known TIDs. Discovery runs only after a successful known-event read and a permitted catalog page | Corroborate missing lists and corrections. EDHTop16 is not a second copy of the field. No anonymous assumption, token extraction, query-ID hunting, HTML crawl or challenge bypass. An invalid persisted query or denial disables the adapter. |

Without either working adapter, Pulse reports **results stale** and leaves the last
good revision in place. Other eligible feeds can continue on their own adapters.

Leagues, team events and explicitly casual events stay out of the pool. EDH is not
treated as proof of cEDH: confirmed competitive, likely and unknown labels stay
filterable. Mirrored events count once when they share an exact upstream organizer
TID or another verified canonical reference. Date, venue, size and normalized name
are hints only.

Count once uses event-local entry keys. Equal lists at different registrations stay
distinct. Player names are not persisted, except the public `Deleted User` label.

The optional per-user LaunchAgent calls `scripts/pulse.py tick` at load and on an
hourly calendar interval. The plist must not contain API keys. A tick applies
already-known effective dates locally, then runs at most one catch-up batch when
several 48-hour deadlines were missed. After a successful batch Pulse issues at
most one digest. The `#/pulse` page and loopback `/api/pulse` endpoints read that
local state; they do not poll feeds.
