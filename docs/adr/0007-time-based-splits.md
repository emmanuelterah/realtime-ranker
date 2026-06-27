# 0007. Time-based splits and a cold-start holdout

**Status:** Accepted

## Context

A recommender predicts the future from the past. Any evaluation that lets a
user's later behaviour into training, or labels an impression with outcomes
that the model could not yet have seen, overstates quality. These errors do
not raise exceptions; they show up later as a gap between offline and online
results.

## Decision

- Labels come from an ASOF join that credits each outcome to the latest
  earlier impression of the same user and item within 24 hours. Impressions
  younger than that window are dropped as immature.
- Splits are by time: the first 70% of the labeled span trains, the next 15%
  validates, the last 15% tests.
- A salted hash of `user_id` holds about 5% of users out of training
  entirely. They appear only in test, as a cold-start segment.
- Models see history through one function, `Dataset.fit_events(cutoff)`, and
  the popularity builder raises `LeakageError` on any event at or after its
  cutoff.

## Alternatives considered

- **Random splits.** Simple and common, and they leak future behaviour into
  training.
- **Leave-last-one-out per user.** Standard in academic recommender work, but
  the "last" interaction of different users falls at different times, so
  training still contains events later than some test events.
- **No cold-start holdout.** Then nothing measures how the system behaves for
  users it has never seen, which is a large share of real traffic.

## Consequences

- Each rule has a dedicated test in `tests/leakage`.
- Time splits give smaller training sets than random splits and lower, more
  honest metrics.
- The cold-start segment is small (37 test requests on synthetic data), so its
  intervals are wide.
