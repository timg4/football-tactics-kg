# Football Tactics Knowledge Graph

**Tactical pattern discovery and team style comparison on a full Premier League season.**

![Streamlit dashboard comparing Leicester City and Manchester City](assets/dashboard_compare.png)

One full season of StatsBomb event data (Premier League 2015/16, 380 matches,
~1.3M events) loaded into a temporal knowledge graph in Neo4j. Three tactical
patterns are defined as graph queries and as recursive Datalog rules, written back
into the graph, and used to compare the playing styles of all 20 teams in a
Streamlit dashboard. On top of that, KG embeddings (TransE, ComplEx) are trained
with PyKEEN.

**Key findings**

- **Leicester City, the surprise champions, were the most direct team in the league:**
  2.2 fast transitions per match (own half → shot within 15 s), more than any other side.
- **Tottenham, Liverpool and Man City pressed the most**, with 14–16 ball regains per
  match within 5 s of pressure in the opponent half.
- **The fast-transition pattern matches StatsBomb's own labels:** 30.5% of detected
  transitions are tagged "From Counter" by StatsBomb, vs. 1.8% of all possessions.
- **Cypher and recursive SQL agree exactly** on every match (9,121 and 979 pattern instances).

Built by Tim Greß and Jan Tölken as a mini-project for *Knowledge Graphs*
(TU Wien, 2026S).

## Dashboard

**Leicester's counter-attacks:** where the ball was won (green), where the shot came from (red), goals (stars).

![Team profile: Leicester City style radar and counter-attack pitch map](assets/dashboard_team_profile.png)

**Fastest counter goal of the season**, rebuilt from the event chain in the graph: Okazaki vs. Aston Villa, 7.0 s from recovery to goal.

![Signature counter-attack: Okazaki vs. Aston Villa](assets/dashboard_signature_goal.png)

## Pipeline

```
StatsBomb JSON --> Neo4j graph --> patterns P1-P3 --> style metrics --> dashboard
                   (events,        (Cypher, written    per team
                    NEXT chain,     back as nodes;
                    possessions,    Datalog/SQL as
                    zones)          cross-check)
                        \
                         --> triples --> PyKEEN (TransE, ComplEx)
```

1. **Graph** (`src/ingest`): every event is a node, `NEXT` edges give the order
   within a match, possessions and a 3×3 pitch grid are nodes as well.
   Schema and mapping: [docs/schema.md](docs/schema.md).
2. **Patterns** (`src/patterns`): three tactical patterns as Cypher queries, every
   match is stored as a `PatternInstance` node with edges to the events it came
   from. Definitions: [docs/patterns.md](docs/patterns.md).
3. **Datalog** (`src/datalog`): P1 (recursive) and P2 as Soufflé rules and as
   recursive SQL in DuckDB, compared with the Cypher results per match.
4. **Style comparison** (`src/dashboard`): per-team metrics from the pattern
   instances and a Streamlit dashboard.
5. **Embeddings** (`src/embeddings`): the player/team layer exported as triples,
   link prediction with TransE and ComplEx over 8 seeds.

## Patterns

| Pattern | Idea | Instances |
|---|---|---|
| P1 Pressing regain | pressure in the opponent half, ball won back within 5 s | 9,121 |
| P2 Fast transition | open-play possession starting in the own half, shot within 15 s and ≥ 30 units forward | 979 |
| P3 Wide build-up | Regular Play possession with ≥ 3 own events in the wide middle third, then entry into the final third on a wing | 6,998 |

## Results

**Graph**: 1,313,773 events, 71,884 possessions, 644 players, 380 matches,
20 teams. `verify.py` checks the event count and `NEXT` chain of every match
against the source files.

**Validation** against StatsBomb labels: 30.5 % of P2 possessions are labelled
"From Counter" by StatsBomb vs. 1.8 % of all possessions. P1 overlaps only
weakly with the `counterpress` flag (39.6 % vs. 36.9 %), which measures
something different (pressing after losing the ball, successful or not).

**Datalog cross-check**: the DuckDB version of P1 and P2 gives exactly the same
number of instances per match as Cypher (9,121 and 979).

**Team styles**: most pressing are Tottenham, Liverpool and Man City, most direct
is Leicester (the champions of that season, known for counter-attacks), most
wide build-up is Man United.

**Embeddings** (filtered link prediction on the test split, mean ± std over 8 seeds):

| Model | MRR | Hits@1 | Hits@3 | Hits@10 |
|---|---|---|---|---|
| TransE | 0.266 ± 0.010 | 0.037 ± 0.009 | 0.404 ± 0.021 | 0.722 ± 0.015 |
| ComplEx | 0.321 ± 0.025 | 0.176 ± 0.029 | 0.395 ± 0.029 | 0.608 ± 0.023 |

TransE almost never ranks the right entity first but often has it in the top 10,
which fits the known problem of translation models with 1-to-N relations
(many players → one team). We also checked if a team's nearest neighbour in the
embedding space is in the same style cluster as in the dashboard: this is not
better than chance (ComplEx 7.8/20, TransE 4.9/20, chance 6.0/20). With a single
seed we first got 9/20, which is why all embedding numbers are over 8 seeds.

All numbers above can be reproduced with the scripts below. The small result
files are committed in `generated/` (style metrics, PROFILE plans before/after
the index fix, embedding results).

## Setup

Needs Docker and Python (tested with 3.13).

```bash
# StatsBomb data (~12 GB, not in the repo)
git clone https://github.com/statsbomb/open-data.git

# Neo4j 5.26 + APOC, browser on http://localhost:7474 (neo4j / kgfootball)
docker compose up -d

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Running

```bash
# 1. build the graph (~20 min, can be restarted, already loaded matches are skipped)
python -m src.ingest.load
python -m src.ingest.verify

# 2. patterns
python -m src.patterns.run
python -m src.patterns.validate
python -m src.patterns.profile          # PROFILE plans -> generated/profiles/

# 3. Datalog / recursive SQL cross-check
python -m src.datalog.export --tsv
python -m src.datalog.run_duckdb
# Soufflé (macOS/Linux only), then run run_duckdb again to compare its output:
souffle -F generated/datalog -D generated/datalog src/datalog/p1.dl
souffle -F generated/datalog -D generated/datalog src/datalog/p2.dl

# 4. style metrics + dashboard
python -m src.dashboard.metrics
python -m src.dashboard.fetch_assets    # optional: club crests
streamlit run src/dashboard/app.py
```

Embeddings use their own venv because of torch:

```bash
python -m src.embeddings.export_triples           # in .venv, needs Neo4j

python -m venv .venv-emb
source .venv-emb/bin/activate
pip install -r requirements-embeddings.txt
python -m src.embeddings.train                    # one run (seed 1040)
python -m src.embeddings.sweep                    # 8 seeds -> generated/embeddings/sweep.json
```

## Repository

```
src/
  ingest/       JSON -> Neo4j loader, verification
  patterns/     P1-P3 in Cypher, materialization, validation, profiling
  datalog/      Soufflé rules (p1.dl, p2.dl), fact export, DuckDB runner
  dashboard/    style metrics, Streamlit app, crest download
  embeddings/   triple export, training, multi-seed sweep
docs/
  schema.md     graph schema, data model choice, JSON mapping
  patterns.md   pattern definitions, validation, metrics
  proposal.pdf  our one-page proposal
generated/      results (the Datalog fact files are not committed, ~400 MB)
```

## Notes

- Soufflé has no Windows build. On Windows the rules run through the DuckDB
  version, which is the same logic in recursive SQL.
- All coordinates in StatsBomb are from the acting team's view (x = 120 is the
  opponent's goal), so "own half" is `x < 60` for every event.

## Data

[StatsBomb Open Data](https://github.com/statsbomb/open-data), used under the
StatsBomb non-commercial licence. Club crests are downloaded from TheSportsDB
and are trademarks of the clubs, they are not part of this repository.
