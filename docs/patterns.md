# Tactical patterns

Definitions of the three patterns over the schema in `schema.md`. All three are
implemented in Cypher (`src/patterns/cypher.py`), P1 and P2 also as Datalog
(`src/datalog/p1.dl`, `p2.dl`) and as recursive SQL for DuckDB
(`src/datalog/run_duckdb.py`).

Coordinates are always from the acting team's view (x = 120 is the opponent's
goal), so "opponent half" is `x ≥ 60` for every team.

## P1: Pressing regain

A team presses high and wins the ball back within a few seconds.

A `Pressure` event `p` by team T with `p.x ≥ 60` counts if one of these holds
within 5 seconds (same period):

- **(a)** along the `NEXT` chain (at most 10 hops) there is a regain event by T:
  a `BallRecovery` that did not fail, or an `Interception` / `Duel` with outcome
  `Won`, `Success In Play` or `Success Out`
- **(b)** the next possession belongs to T and its first event is within 5 s of
  the pressure

Branch (b) is needed because many turnovers after a press are not logged as a
recovery event (e.g. the opponent passes the ball straight to us). A pressure
that fulfils both branches still gives only one instance.

Parameters: `minX = 60`, `dt = 5 s`, `k = 10` hops.

## P2: Fast transition (counter-attack)

A team wins the ball deep and shoots quickly.

A possession of team T counts if

1. it is open play (not From Corner / Free Kick / Throw In / Kick Off / Penalty),
2. its first event with a location lies in T's own half (`x ≤ 60`),
3. it contains a shot by T within 15 s of that first event (same period),
4. the shot is at least 30 units further up the pitch than the first event.

A possession with two such shots gives two instances.

Parameters: `tMax = 15 s`, `minProgress = 30`, own half `60`.

## P3: Wide build-up

A team builds up through the wings into the final third.

A `Regular Play` possession of team T counts if

1. at least 3 events **of T** are in the wide middle-third zones
   (`middle-left`, `middle-right`),
2. a later event of T (higher `idx` than the 3rd wide event) is in
   `final-left` or `final-right`.

Only T's own events are counted because possessions also contain events of the
defending team (pressures, duels).

Parameter: `n = 3`.

## PatternInstance nodes

Every match of a pattern is written back into the graph:

```
(:PatternInstance {pattern, match_id, anchor, team_id, params, t_start, t_end, period})
  -[:MATCHES]->      events / possession that make up the instance
  -[:FOUND_IN]->     (:Match)
  -[:EXHIBITED_BY]-> (:Team)
```

| Pattern | `anchor` | `MATCHES` edges to |
|---|---|---|
| P1 | event_id of the pressure | pressure, regain event (branch b: first event of the new possession) |
| P2 | event_id of the shot | first event, shot, possession |
| P3 | possession number | possession, wide events, final-third entry |

The nodes are MERGEd on `(pattern, match_id, anchor)`, so running the patterns
again does not create duplicates. `params` stores the parameters as JSON.

Result for the season: **9,121 P1, 979 P2, 6,998 P3** instances.

## Datalog version

P1 in Soufflé syntax, the recursive part:

```
reach(P, E, 1) :-
    pressure(P, _, _, TS, PD), next(P, E),
    event(E, _, _, PD, TE, _, _, _, _, _), TE - TS <= DT.
reach(P, E, D + 1) :-
    reach(P, M, D), D < 10, next(M, E),
    pressure(P, _, _, TS, PD),
    event(E, _, _, PD, TE, _, _, _, _, _), TE - TS <= DT.

p1(P) :- pressure(P, _, T, _, _), reach(P, R, _), wins_ball(R, T).   // branch a
p1(P) :- pressure(P, M, T, TS, PD), part_of(P, M, PO),               // branch b
         possession(M, PO + 1, T, _), part_of(F, M, PO + 1),
         event(F, M, _, PD, TF, _, _, _, _, _), TF - TS <= DT.
```

Facts come from `python -m src.datalog.export --tsv`. `run_duckdb.py` compares
the per-match counts of DuckDB (and of Soufflé, if its output files exist) with
the Cypher instances.

## Checks against StatsBomb's own labels

`python -m src.patterns.validate`

- P2 vs `play_pattern = 'From Counter'`: 30.5 % of P2 possessions carry the
  label, compared to 1.8 % of all possessions. 67.8 % of the From-Counter
  possessions with a shot are found by P2.
- P1 vs the `counterpress` flag: 39.6 % of P1 pressures are flagged, compared to
  36.9 % of all pressures in the opponent half. Weak, but the flag means
  "pressing right after losing the ball" (successful or not), P1 means
  "pressing that wins the ball", so we did not expect a strong overlap.

## Team-style metrics

Computed by `src/dashboard/metrics.py`, always relative to the opportunities:

| Metric | Definition |
|---|---|
| pressing | P1 instances / opponent possessions |
| directness | P2 instances / own open-play possessions starting in the own half |
| wide | P3 instances / own Regular Play possessions that reach the final third |
| possession_share | own possessions / all possessions in the team's matches |
| avg_poss_len | average number of events per own possession |

The dashboard z-scores these five values for the radar, the similarity and the
Ward clustering (4 groups).
