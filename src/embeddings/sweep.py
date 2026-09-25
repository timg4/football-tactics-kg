"""Repeat the embedding experiment over several seeds.

On a graph this small a single run is not reliable (the team-cluster check
jumped between 4/20 and 11/20 depending on the seed), so we report mean and
standard deviation over 8 seeds and test the cluster agreement against the
chance level that follows from the actual cluster sizes.

Usage:  .venv-emb/Scripts/python -m src.embeddings.sweep
Writes: generated/embeddings/sweep.json
"""

import json
from collections import Counter

import numpy as np
from scipy import stats

from .train import OUT_DIR, TRIPLES, style_clusters, team_neighbours, train

SEEDS = [42, 1040, 7, 123, 2024, 99, 512, 2718]
MODELS = ("TransE", "ComplEx")
KEYS = ("mrr", "hits@1", "hits@3", "hits@10")


def chance_baseline(clusters, teams):
    # expected number of teams whose random neighbour is in the same cluster:
    # sum over teams of (own cluster size - 1) / (N - 1)
    sizes = Counter(clusters[t] for t in teams)
    n = len(teams)
    return sum((sizes[clusters[t]] - 1) / (n - 1) for t in teams)


def main():
    from pykeen.triples import TriplesFactory

    clusters = style_clusters()
    base_tf = TriplesFactory.from_path(str(TRIPLES))
    teams = [t for t in clusters if t in base_tf.entity_to_id]
    baseline = chance_baseline(clusters, teams)
    print(f"{base_tf.num_triples} triples, {len(teams)} teams, "
          f"chance same-cluster baseline = {baseline:.1f}/{len(teams)}\n")

    results = {m: {**{k: [] for k in KEYS}, "cluster": []} for m in MODELS}

    for seed in SEEDS:
        tf = TriplesFactory.from_path(str(TRIPLES))
        training, testing, validation = tf.split([0.8, 0.1, 0.1], random_state=seed)
        for model_name in MODELS:
            res, metrics = train(model_name, training, validation, testing, seed=seed)
            nn = team_neighbours(res, tf, teams)
            agree = sum(clusters[t] == clusters[nn[t][0]] for t in teams)
            for k in KEYS:
                results[model_name][k].append(float(metrics[k]))
            results[model_name]["cluster"].append(int(agree))
            print(f"seed {seed:>4} {model_name:<8} "
                  + " ".join(f"{k}={metrics[k]:.3f}" for k in KEYS)
                  + f" cluster={agree}/{len(teams)}")

    # std = spread over the 8 runs (numpy default, ddof=0)
    summary = {"seeds": SEEDS, "n_teams": len(teams), "chance_cluster": baseline,
               "models": {}}
    print()
    for model_name in MODELS:
        row = results[model_name]
        out = {}
        for k in (*KEYS, "cluster"):
            a = np.array(row[k])
            out[k] = dict(mean=float(a.mean()), std=float(a.std()),
                          min=float(a.min()), max=float(a.max()), per_seed=row[k])
        t = stats.ttest_1samp(row["cluster"], baseline)
        out["cluster_vs_chance"] = dict(t=float(t.statistic), p=float(t.pvalue))
        summary["models"][model_name] = out
        print(f"{model_name:<8} "
              + "  ".join(f"{k}={out[k]['mean']:.3f}+/-{out[k]['std']:.3f}" for k in KEYS)
              + f"  cluster={out['cluster']['mean']:.1f}+/-{out['cluster']['std']:.1f}"
              f" [{out['cluster']['min']:.0f}-{out['cluster']['max']:.0f}]"
              f"  vs chance: t={t.statistic:.2f} p={t.pvalue:.3f}")

    (OUT_DIR / "sweep.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n-> {OUT_DIR / 'sweep.json'}")


if __name__ == "__main__":
    main()
