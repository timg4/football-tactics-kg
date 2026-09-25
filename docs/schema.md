# KG schema

Neo4j 5 property graph built from StatsBomb Open Data (event format v4),
Premier League 2015/16 (competition 2, season 27). Loader: `src/ingest/load.py`.

## Design goals

The schema follows from what the tactical patterns need:

1. **Temporal order**: patterns are sequences ("pressure, then a recovery within 5 s").
2. **Possession grouping**: patterns happen inside possessions or look at the next one.
3. **Spatial context**: patterns talk about pitch areas (own half, wings, final third).
4. **Participation**: results have to be aggregated per team (and sometimes per player).

## Why a property graph

| Model | Trade-off for our data |
|---|---|
| Relational tables | Same shape as the source, but a sequence pattern becomes a chain of self-joins and variable-length sequences need recursive CTEs (we did this in DuckDB as a comparison, it works but is hard to read). |
| RDF | An event has ~10 attributes, as triples that means many statements per event, and putting time on a relation needs reification or RDF-star. Linking to other datasets would be easier though. |
| Temporal KG (edges with validity intervals) | Made for facts that hold over a period (contracts, transfers). Our events happen at one point in time. |
| **Property graph (used)** | An event is one node with its properties, temporal order is an edge, so a pattern is a path and maps directly to Cypher (and to Datalog facts). |

## Nodes

| Label | Key | Properties |
|---|---|---|
| `:Match` | `match_id` | `date, kickoff, week, home_score, away_score, stadium, referee` |
| `:Team` | `team_id` | `name` |
| `:Player` | `player_id` | `name, country` |
| `:Event` | `event_id` | `match_id, idx, period, minute, second, timestamp_s, type, play_pattern, x, y, duration, under_pressure, counterpress, off_camera` (Starting XI events also `formation`) |
| `:Possession` | `(match_id, possession)` | `play_pattern` |
| `:Zone` | `zone_id` | `third, channel` |
| `:PatternInstance` | `(pattern, match_id, anchor)` | `team_id, params, t_start, t_end, period`, written by `src/patterns/run.py` |

Every event of a match becomes an `:Event` node, also administrative ones
(substitutions, half start/end, ...), so the `NEXT` chain has no gaps.
`timestamp_s` is seconds since the start of the period.

15 of the 33 event types get an extra subtype label with type-specific properties:

| Label | Extra properties |
|---|---|
| `:Pass` | `length, height, body_part, pass_type, outcome, end_x, end_y, cross, switch, through_ball` (+ `RECEIVED_BY` edge) |
| `:Shot` | `xg, outcome, technique, body_part, end_x, end_y` |
| `:Carry` | `end_x, end_y` |
| `:BallRecovery` | `recovery_failure` |
| `:Pressure`, `:BallReceipt`, `:Interception`, `:Duel`, `:Dribble`, `:Clearance`, `:Block`, `:Dispossessed`, `:FoulCommitted`, `:FoulWon`, `:Goalkeeper` | `outcome` if the event has one |

StatsBomb leaves out `outcome` for completed passes, the loader sets it to
`"Complete"`. The other 18 types stay plain `:Event` nodes and can get a label
later without loading the season again.

## Relationships

| Relationship | From → To | Properties |
|---|---|---|
| `NEXT` | Event → Event | consecutive `index` within a match |
| `PART_OF` | Event → Possession | |
| `IN_MATCH` | Possession → Match | |
| `POSSESSION_BY` | Possession → Team | |
| `BY_TEAM` | Event → Team | |
| `BY_PLAYER` | Event → Player | (not every event has a player) |
| `RECEIVED_BY` | Pass → Player | |
| `IN_ZONE` | Event → Zone | (only events with a location) |
| `RELATED_TO` | Event → Event | StatsBomb `related_events`, one edge per pair |
| `HOME_IN` / `AWAY_IN` | Team → Match | `formation` |
| `PLAYED_IN` | Player → Match | `team_id, jersey, position, from_minute, to_minute` |
| `MATCHES` | PatternInstance → Event / Possession | provenance of an instance |
| `FOUND_IN` | PatternInstance → Match | |
| `EXHIBITED_BY` | PatternInstance → Team | |

```mermaid
graph LR
  P[Player] -- PLAYED_IN --> M[Match]
  T[Team] -- HOME_IN/AWAY_IN --> M
  E1[Event:Pass] -- NEXT --> E2[Event:Shot]
  E1 -- BY_PLAYER --> P
  E1 -- RECEIVED_BY --> P
  E1 -- BY_TEAM --> T
  E1 -- IN_ZONE --> Z[Zone]
  E1 -- PART_OF --> Po[Possession]
  E2 -- PART_OF --> Po
  Po -- IN_MATCH --> M
  Po -- POSSESSION_BY --> T
  PI[PatternInstance] -. MATCHES .-> E1
  PI -. FOUND_IN .-> M
  PI -. EXHIBITED_BY .-> T
```

## Coordinates and zones

Pitch is x ∈ [0,120], y ∈ [0,80]. StatsBomb stores every location from the view
of the acting team (it attacks towards x = 120), so "own half" is always `x < 60`
and nothing has to be flipped between halves.

The 9 `:Zone` nodes are a 3×3 grid:

- third: defensive `x < 40`, middle `40 ≤ x < 80`, final `x ≥ 80`
- channel: left `y < 18`, central `18 ≤ y ≤ 62`, right `y > 62` (18/62 = width of the penalty box)

The raw `x, y` stay on the events, so a finer grid could be added later.

## Mapping from the JSON files

| Source | Graph |
|---|---|
| `matches/2/27.json` (one file for the season) | `:Match`, `:Team`, `HOME_IN` / `AWAY_IN` |
| `lineups/<match_id>.json` | `:Player`, `PLAYED_IN` (only players with a position) |
| `events/<match_id>.json`, one entry | `:Event` + subtype label, `BY_TEAM`, `BY_PLAYER`, `IN_ZONE` |
| consecutive `index` | `NEXT` |
| `possession`, `possession_team` | `:Possession`, `PART_OF`, `IN_MATCH`, `POSSESSION_BY` |
| `pass.recipient` | `RECEIVED_BY` |
| `related_events` | `RELATED_TO` |
| `tactics.formation` of the Starting XI events | `formation` on `HOME_IN` / `AWAY_IN` |

StatsBomb ids are the same across all files, so no record linkage was needed.

Each match is written in one transaction. The loader skips matches that already
have events, so an interrupted load can simply be restarted.

## Indexes

Unique constraints on `Match(match_id)`, `Team(team_id)`, `Player(player_id)`,
`Event(event_id)`, `Zone(zone_id)`. Indexes on `Possession(match_id, possession)`,
`Event(match_id, idx)`, `Event(type)`, and (added for the pattern queries)
`Event(match_id)`, `Possession(match_id)`, `PatternInstance(pattern, match_id, anchor)`.

Relationship lookups always go through `:Event {event_id: ...}`. Matching on a
subtype label like `(:Pass {event_id: ...})` does not use the unique index,
because indexes in Neo4j belong to one label; this made the first version of
the loader slower with every match.

## Size after loading

380 matches, 20 teams, 644 players, 9 zones, 1,313,773 events, 71,884
possessions, 17,098 pattern instances. `python -m src.ingest.verify` checks the
event count and the `NEXT` chain of every match against the JSON files.
