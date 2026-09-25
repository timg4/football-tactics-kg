"""Check the loaded graph against the source JSON files.

Usage: python -m src.ingest.verify
"""

import json

from . import common
from .common import DATA_DIR


def main():
    driver = common.get_driver()
    failures = []

    def check(name, cond, detail=""):
        print(f"{'OK  ' if cond else 'FAIL'} {name}{': ' + str(detail) if detail else ''}")
        if not cond:
            failures.append(name)

    with driver.session() as s:
        counts = {r["label"]: r["n"] for r in s.run(
            "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n")}
        print("Node counts:", dict(sorted(counts.items(), key=lambda kv: -kv[1])))
        check("teams", counts.get("Team", 0) == 20, counts.get("Team"))
        check("zones", counts.get("Zone", 0) == 9, counts.get("Zone"))

        # events and NEXT edges per match, compared with the length of every event file
        per_match = {r["mid"]: (r["nodes"], r["next_edges"]) for r in s.run("""
            MATCH (e:Event)
            OPTIONAL MATCH (e)-[r:NEXT]->(:Event)
            RETURN e.match_id AS mid, count(DISTINCT e) AS nodes, count(r) AS next_edges
        """)}
        check("matches with events", len(per_match) > 0, len(per_match))
        bad_count, bad_chain, src_total = [], [], 0
        for mid, (nodes, next_edges) in sorted(per_match.items()):
            src_n = len(json.loads((DATA_DIR / "events" / f"{mid}.json").read_text(encoding="utf-8")))
            src_total += src_n
            if nodes != src_n:
                bad_count.append(mid)
            if next_edges != src_n - 1:
                bad_chain.append(mid)
        check(f"event count equals file length ({len(per_match)} matches)", not bad_count,
              bad_count[:5])
        check("NEXT chain has n-1 edges per match", not bad_chain, bad_chain[:5])
        check("total events", counts.get("Event") == src_total,
              f"kg={counts.get('Event')} src={src_total}")

        # exactly one chain start (in-degree 0) per match
        row = s.run("""
            MATCH (e:Event) WHERE NOT (:Event)-[:NEXT]->(e)
            RETURN count(e) AS starts
        """).single()
        check("one NEXT chain start per match", row["starts"] == len(per_match),
              f"{row['starts']} starts / {len(per_match)} matches")

        row = s.run("""
            MATCH (e:Event)
            OPTIONAL MATCH (e)-[:PART_OF]->(p:Possession)
            WITH e, count(p) AS np WHERE np <> 1
            RETURN count(e) AS bad
        """).single()
        check("every event in exactly one possession", row["bad"] == 0, row["bad"])

        row = s.run("""
            MATCH (p:Possession) WHERE NOT (p)-[:POSSESSION_BY]->(:Team)
            RETURN count(p) AS bad
        """).single()
        check("every possession has a team", row["bad"] == 0, row["bad"])

        # only meaningful after a complete load
        if len(per_match) == 380:
            row = s.run("""
                MATCH (t:Team)-[r:HOME_IN|AWAY_IN]->(:Match)
                WITH t, count(r) AS games
                RETURN min(games) AS lo, max(games) AS hi
            """).single()
            check("38 games per team", row["lo"] == 38 and row["hi"] == 38,
                  f"min={row['lo']} max={row['hi']}")

    driver.close()
    print("\nAll checks passed." if not failures else f"\n{len(failures)} FAILURES: {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
