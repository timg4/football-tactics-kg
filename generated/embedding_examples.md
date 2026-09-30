# Embedding examples (ComplEx)

- model: ComplEx, embedding_dim=64, 150 epochs, batch 256, lr 0.01, 80/10/10 split (same settings as src/embeddings/sweep.py)
- seed: **2718** (ComplEx MRR in the sweep 0.3195, 8-seed mean 0.3207, closest seed to the mean)
- retrained (the sweep does not store models); MRR of this run: 0.3195, hits@1 0.1892, hits@10 0.6016
- 9300 triples, 596 entities, 4 relations; split sizes train 7440, valid 930, test 930
- entity vectors: shape (64,), dtype torch.complex64; relation vectors: shape (64,), dtype torch.complex64
- score: ComplEx score Re(<h, r, conj(t)>), higher = more plausible
- rank: tail prediction (h, r, ?) against all 596 entities, other true tails (train+valid+test) removed; 1 = best

## 1) Example triples

Selection: fixed picks for Vardy / Kanté / Mahrez (one per relation, preferred tail if it exists, else the head's first triple); 5th = first triple in the test split whose head is a Leicester player.

| # | head | relation | tail | split | score | filtered rank |
|---|---|---|---|---|---|---|
| 1 | Jamie Vardy | plays_for | Leicester City | train | 23.143 | 1 |
| 2 | N''Golo Kanté | plays_position | Left Defensive Midfield | train | 6.087 | 1 |
| 3 | Riyad Mahrez | passes_to | Jamie Vardy | train | 5.218 | 1 |
| 4 | Jamie Vardy | exhibits_pattern | P2 (fast transition) | train | 4.548 | 1 |
| 5 | Ritchie De Laet | passes_to | Andrew Philip King | test | 8.041 | 1 |

## 2) True positive

Rule: first triple in the order of the test split with relation passes_to or plays_for whose correct tail gets filtered rank 1.

- triple: (James Ward-Prowse, passes_to, Cédric Ricardo Alves Soares), split test (not seen in training)
- score 6.172, filtered rank 1
- second-best candidate: Charlie Austin (player), score 2.027
- head: James Ward-Prowse (Southampton; Center Attacking Midfield, Left Center Midfield, Left Defensive Midfield, Left Wing, Right Center Midfield, Right Defensive Midfield, Right Midfield, Right Wing); tail: Cédric Ricardo Alves Soares (Southampton; Left Center Midfield, Right Back, Right Wing Back)

## 3) False positive

Rule: first plays_for triple in the order of the test split; the highest-scoring candidate that is not a true tail of (head, plays_for) anywhere in train+valid+test.

- test triple: (Sebastián Coates Nión, plays_for, Sunderland), correct tail at filtered rank 51, score 8.048
- highest false prediction: **Micah Richards** (player), filtered rank 1, score 12.967
- highest false prediction of type team: **Southampton**, filtered rank 105, score 5.747
- why false: in the 380 lineup files of the season, Sebastián Coates Nión is in 0 matchday squads of Southampton (0 appearances). His squads per team: Sunderland 22 squads / 16 appearances
- head: Sebastián Coates Nión (Sunderland; Center Attacking Midfield, Right Center Back)
- top 10 false candidates (team; positions): Micah Richards (Aston Villa; Center Back, Right Back, Right Center Back), Vincent Kompany (Manchester City; Right Center Back), Fabricio Coloccini (Newcastle United; Center Back, Left Center Back, Right Center Back), Samir Nasri (Manchester City; Center Attacking Midfield, Left Defensive Midfield, Left Midfield, Left Wing, Right Center Forward, Right Midfield, Right Wing), Tetchi Jores Charlemagne Ulrich Okore (Aston Villa; Right Center Back), Bacary Sagna (Manchester City; Left Back, Right Back), Sergio Leonel Agüero del Castillo (Manchester City; Center Forward, Left Center Forward, Right Center Forward), James Tomkins (West Ham United; Left Center Back, Right Back, Right Center Back, Right Center Forward), Paul Dummett (Newcastle United; Left Back), Aleksandar Mitrović (Newcastle United; Center Forward, Left Center Forward, Right Center Forward, Right Defensive Midfield, Right Midfield)

## 4) Observations (computed)

- 10 of the top 10 false candidates for (head, plays_for, ?) are players, not teams; 6 of them share at least one position with Sebastián Coates Nión; 103 non-team entities score higher than the best wrong team.
