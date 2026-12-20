# 0027. Outcomes credited to the list a click names, last-touch otherwise

**Status:** Accepted

## Context

Training labels, the outcome report and the online counts all credited a
click to the user's latest impression of the item (last-touch). When a user
is shown the same item again before clicking, the click moves to the newer
list. In a live run that moved 54% of simulated clicks, inflated a planted
+8.5-point change between versions to +30.4, and in a randomized canary
shrank the difference to +1.6. The event schema already allowed a
`request_id` on views, carts and purchases, but nothing used it.

## Decision

- **Two steps, everywhere.** An interaction carrying the `request_id` of a
  list that showed its item to that user at or before it is credited to that
  impression. Any other interaction, including one whose tag names a list that
  did not show the item, falls back to last-touch.
- **The same rule in all three places:** the training labels
  (`ranker.training.dataset`), the offline report (`ranker.offline.outcomes`,
  and with it the A/B analysis) and the feature writer's online counts.
- **Coverage is reported.** The report counts interactions credited by list,
  by last-touch, and by last-touch although tagged;
  `ranker_outcome_attribution_total{method}` counts the same online.

## Alternatives considered

- **Requiring the tag.** Exact, but clients that do not tag yet would show no
  clicks.
- **Only in monitoring.** Training would then learn from one definition of a
  click and be judged on another.

## Consequences

- With every click tagged, the before-and-after run gave both versions'
  planted rates within their intervals and a change of +9.7 [6.9, 12.5] for
  +8.5 planted. The canary run gave +10.8 [7.0, 14.5] on all its lists. Half
  tagging removed about two fifths of the error.
- Labels of the synthetic and RetailRocket snapshots, which carry no tags, are
  unchanged.
- The online tracker keeps every impression by list rather than only the
  latest per (user, item): 6.5 µs and about 440 bytes per impression, up from
  4.7 µs and 300 bytes; the feature writer's file-to-Redis throughput with
  tracking went from 23,400 to 19,100 events per second against none.
- A tag is trusted only if that list showed the item to that user before the
  interaction; anything else is counted as a fallback, so a client sending
  wrong ids is visible.
