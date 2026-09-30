"""Concrete examples from the ComplEx model for the report: a few triples with
their scores and ranks, one true positive and one false positive.

Retrains ComplEx with the sweep settings for the seed whose MRR is closest to the
8-seed mean (the sweep does not store models). Everything is tail prediction
(h, r, ?) ranked against all 596 entities, filtered like the PyKEEN evaluation
(other true tails from train+valid+test are removed).

Usage:  .venv-emb/Scripts/python -m src.embeddings.examples
Writes: generated/embedding_examples.md
"""

import json
from collections import defaultdict
from pathlib import Path

import torch

from .train import OUT_DIR, TRIPLES, train

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "open-data" / "data"
OUT_FILE = REPO_ROOT / "generated" / "embedding_examples.md"
MODEL = "ComplEx"

PATTERN_NAMES = {"P1": "P1 (pressing regain)", "P2": "P2 (fast transition)",
                 "P3": "P3 (wide build-up)"}
# examples 1-4: one triple per relation for Leicester's best-known players,
# (head, relation, preferred tail); falls back to the head's first triple
EXAMPLE_PICKS = [
    ("Jamie Vardy", "plays_for", "Leicester City"),
    ("N''Golo Kanté", "plays_position", None),
    ("Riyad Mahrez", "passes_to", "Jamie Vardy"),
    ("Jamie Vardy", "exhibits_pattern", "P2"),
]
TP_RELATIONS = ("passes_to", "plays_for")


def pick_seed():
    sweep = json.loads((OUT_DIR / "sweep.json").read_text(encoding="utf-8"))
    mrr = sweep["models"][MODEL]["mrr"]
    per_seed = dict(zip(sweep["seeds"], mrr["per_seed"]))
    seed = min(per_seed, key=lambda s: abs(per_seed[s] - mrr["mean"]))
    return seed, per_seed[seed], mrr["mean"]


def lineup_index():
    """(player, team) -> [matchday squads, appearances] over the 380 lineups."""
    matches = json.loads((DATA_DIR / "matches" / "2" / "27.json").read_text(encoding="utf-8"))
    idx = defaultdict(lambda: [0, 0])
    for m in matches:
        lineups = json.loads((DATA_DIR / "lineups" / f"{m['match_id']}.json")
                             .read_text(encoding="utf-8"))
        for side in lineups:
            for p in side["lineup"]:
                c = idx[(p["player_name"], side["team_name"])]
                c[0] += 1
                c[1] += bool(p.get("positions"))
    return idx, len(matches)


def main():
    from pykeen.triples import TriplesFactory

    seed, sweep_mrr, mean_mrr = pick_seed()
    tf = TriplesFactory.from_path(str(TRIPLES))
    training, testing, validation = tf.split([0.8, 0.1, 0.1], random_state=seed)
    res, metrics = train(MODEL, training, validation, testing, seed=seed)
    model = res.model.eval()

    label = tf.entity_id_to_label
    rel_label = tf.relation_id_to_label
    eid, rid = tf.entity_to_id, tf.relation_to_id

    split_of = {}
    for name, part in (("train", training), ("valid", validation), ("test", testing)):
        for h, r, t in part.mapped_triples.tolist():
            split_of[(h, r, t)] = name
    true_tails = defaultdict(set)
    for h, r, t in split_of:
        true_tails[(h, r)].add(t)

    teams = {t for h, r, t in split_of if r == rid["plays_for"]}
    positions = {t for h, r, t in split_of if r == rid["plays_position"]}
    patterns = {eid[p] for p in PATTERN_NAMES}

    def kind(e):
        if e in teams:
            return "team"
        if e in positions:
            return "position"
        if e in patterns:
            return "pattern"
        return "player"

    def name(e):
        return PATTERN_NAMES.get(label[e], label[e])

    def tails_of(e, rel_name):
        return sorted(label[t] for t in true_tails[(e, rid[rel_name])])

    def player_info(e):
        return (f"{name(e)} ({', '.join(tails_of(e, 'plays_for'))}; "
                f"{', '.join(tails_of(e, 'plays_position'))})")

    @torch.no_grad()
    def tail_scores(h, r):
        return model.score_t(torch.tensor([[h, r]]))[0]

    def filtered(h, r, t, scores):
        # evaluation filter: drop the other true tails, keep t
        f = scores.clone()
        others = [x for x in true_tails[(h, r)] if x != t]
        f[others] = float("-inf")
        return f

    def rank_of(f, value):
        return 1 + int((f > value).sum())

    def describe(h, r, t):
        s = tail_scores(h, r)
        f = filtered(h, r, t, s)
        return dict(h=name(h), r=rel_label[r], t=name(t),
                    split=split_of.get((h, r, t), "-"), score=float(s[t]),
                    rank=rank_of(f, s[t]), ties=int((f == s[t]).sum()) - 1)

    # representation shape and dtype
    ent = model.entity_representations[0](indices=torch.arange(1))
    rel = model.relation_representations[0](indices=torch.arange(1))

    # 1) examples
    all_triples = list(split_of)
    examples = []
    for head, rel_name, pref in EXAMPLE_PICKS:
        h, r = eid[head], rid[rel_name]
        cands = [x for x in all_triples if x[0] == h and x[1] == r]
        pick = next((x for x in cands if pref and label[x[2]] == pref), cands[0])
        examples.append(pick)
    lei = {h for h, r, t in split_of if r == rid["plays_for"] and label[t] == "Leicester City"}
    fifth = next(x for x in testing.mapped_triples.tolist()
                 if x[0] in lei and tuple(x) not in examples)
    examples.append(tuple(fifth))
    rows = [describe(*x) for x in examples]

    # 2) true positive: first test triple (split order) with filtered rank 1
    tp = None
    for h, r, t in testing.mapped_triples.tolist():
        if rel_label[r] in TP_RELATIONS and describe(h, r, t)["rank"] == 1:
            tp = (h, r, t)
            break
    tp_info = describe(*tp)
    s = tail_scores(tp[0], tp[1])
    f = filtered(*tp, s)
    f[tp[2]] = float("-inf")
    runner_up = int(f.argmax())

    # 3) false positive: first plays_for test triple, best candidate that is
    # not a true tail anywhere in the graph
    fp_h, fp_r, fp_t = next(x for x in testing.mapped_triples.tolist()
                            if rel_label[x[1]] == "plays_for")
    s = tail_scores(fp_h, fp_r)
    f = filtered(fp_h, fp_r, fp_t, s)
    wrong = s.clone()
    wrong[list(true_tails[(fp_h, fp_r)])] = float("-inf")
    order = torch.argsort(wrong, descending=True).tolist()
    fp = order[0]
    fp_team = next(e for e in order if kind(e) == "team")
    top10 = order[:10]
    lineups, n_matches = lineup_index()
    player = label[fp_h]
    player_teams = {team: c for (p, team), c in lineups.items() if p == player}

    # write markdown
    L = []
    L.append("# Embedding examples (ComplEx)\n")
    L.append(f"- model: {MODEL}, embedding_dim=64, 150 epochs, batch 256, lr 0.01, "
             f"80/10/10 split (same settings as src/embeddings/sweep.py)")
    L.append(f"- seed: **{seed}** (ComplEx MRR in the sweep {sweep_mrr:.4f}, "
             f"8-seed mean {mean_mrr:.4f}, closest seed to the mean)")
    L.append(f"- retrained (the sweep does not store models); MRR of this run: "
             f"{float(metrics['mrr']):.4f}, hits@1 {float(metrics['hits@1']):.4f}, "
             f"hits@10 {float(metrics['hits@10']):.4f}")
    L.append(f"- {tf.num_triples} triples, {tf.num_entities} entities, "
             f"{tf.num_relations} relations; split sizes train {training.num_triples}, "
             f"valid {validation.num_triples}, test {testing.num_triples}")
    L.append(f"- entity vectors: shape {tuple(ent.shape[1:])}, dtype {ent.dtype}; "
             f"relation vectors: shape {tuple(rel.shape[1:])}, dtype {rel.dtype}")
    L.append("- score: ComplEx score Re(<h, r, conj(t)>), higher = more plausible")
    L.append("- rank: tail prediction (h, r, ?) against all "
             f"{tf.num_entities} entities, other true tails (train+valid+test) "
             "removed; 1 = best\n")

    L.append("## 1) Example triples\n")
    L.append("Selection: fixed picks for Vardy / Kanté / Mahrez (one per relation, "
             "preferred tail if it exists, else the head's first triple); "
             "5th = first triple in the test split whose head is a Leicester player.\n")
    L.append("| # | head | relation | tail | split | score | filtered rank |")
    L.append("|---|---|---|---|---|---|---|")
    for i, x in enumerate(rows, 1):
        tie = f" ({x['ties']} ties)" if x["ties"] else ""
        L.append(f"| {i} | {x['h']} | {x['r']} | {x['t']} | {x['split']} | "
                 f"{x['score']:.3f} | {x['rank']}{tie} |")

    L.append("\n## 2) True positive\n")
    L.append("Rule: first triple in the order of the test split with relation "
             f"{' or '.join(TP_RELATIONS)} whose correct tail gets filtered rank 1.\n")
    L.append(f"- triple: ({tp_info['h']}, {tp_info['r']}, {tp_info['t']}), split "
             f"{tp_info['split']} (not seen in training)")
    L.append(f"- score {tp_info['score']:.3f}, filtered rank {tp_info['rank']}")
    L.append(f"- second-best candidate: {name(runner_up)} ({kind(runner_up)}), "
             f"score {float(s[runner_up]):.3f}")
    if rel_label[tp[1]] == "passes_to":
        L.append(f"- head: {player_info(tp[0])}; tail: {player_info(tp[2])}")

    L.append("\n## 3) False positive\n")
    L.append("Rule: first plays_for triple in the order of the test split; the "
             "highest-scoring candidate that is not a true tail of "
             "(head, plays_for) anywhere in train+valid+test.\n")
    L.append(f"- test triple: ({player}, plays_for, {name(fp_t)}), "
             f"correct tail at filtered rank {rank_of(f, s[fp_t])}, "
             f"score {float(s[fp_t]):.3f}")
    L.append(f"- highest false prediction: **{name(fp)}** ({kind(fp)}), "
             f"filtered rank {rank_of(f, s[fp])}, score {float(s[fp]):.3f}")
    if kind(fp) != "team":
        L.append(f"- highest false prediction of type team: **{name(fp_team)}**, "
                 f"filtered rank {rank_of(f, s[fp_team])}, score {float(s[fp_team]):.3f}")
    squads, apps = lineups.get((player, label[fp_team]), [0, 0])
    L.append(f"- why false: in the {n_matches} lineup files of the season, {player} "
             f"is in {squads} matchday squads of {label[fp_team]} "
             f"({apps} appearances). His squads per team: "
             + ", ".join(f"{team} {c[0]} squads / {c[1]} appearances"
                         for team, c in sorted(player_teams.items())))
    L.append(f"- head: {player_info(fp_h)}")
    L.append("- top 10 false candidates (team; positions): "
             + ", ".join(player_info(e) if kind(e) == "player" else f"{name(e)} ({kind(e)})"
                         for e in top10))

    # 4) facts behind the false positive
    head_pos = set(tails_of(fp_h, "plays_position"))
    n_players = sum(kind(e) == "player" for e in top10)
    n_shared = sum(kind(e) == "player" and bool(head_pos & set(tails_of(e, "plays_position")))
                   for e in top10)
    n_teams_above = sum(kind(e) != "team" for e in order[:order.index(fp_team)])
    L.append("\n## 4) Observations (computed)\n")
    L.append(f"- {n_players} of the top 10 false candidates for (head, plays_for, ?) are "
             f"players, not teams; {n_shared} of them share at least one position with "
             f"{player}; {n_teams_above} non-team entities score higher than the best "
             f"wrong team.")

    OUT_FILE.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    print(f"\n-> {OUT_FILE}")


if __name__ == "__main__":
    main()
