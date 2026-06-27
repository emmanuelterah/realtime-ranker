# 0001. Popularity as the first model and the permanent fallback

**Status:** Accepted

## Context

A recommender needs something to serve before any learned model exists, and
something to serve when the learned model cannot answer: a new user with no
history, a failed index, a request that has run out of time. It also needs a
baseline, because "the model scores 0.45" means nothing until you know what a
trivial ranking scores.

## Decision

The first model is time-decayed popularity: each positive interaction adds
`weight × 0.5^(age_days / 7)`, with weights 1 for a view, 3 for an add to cart
and 5 for a transaction. Tables are built per surface and locale pair, per
surface, per locale and globally. Impressions do not count; being shown is not
the same as being wanted.

Popularity stays in the service permanently as the bottom of the fallback
ladder. It loads from a small JSON file, does no I/O at request time, and
cannot fail once loaded.

## Alternatives considered

- **Start with a learned model.** Without a baseline there is no way to tell
  whether it learned anything, and without a fallback every model failure is
  an outage.
- **Raw counts without decay.** Items that were popular months ago would
  dominate indefinitely.
- **Count impressions as negatives.** An item shown in position 9 and ignored
  says little about the item. Treating it as a negative punishes whatever the
  previous ranking placed low.

## Consequences

- Every learned model has to beat popularity on the same splits before it can
  serve; the gates encode that.
- Responses from popularity are labelled with a fallback reason whenever a
  better source was expected, so the fallback cannot silently become the norm.
- Popularity tables are normalised per bucket, which makes scores from
  different buckets incomparable. The pipeline orders by bucket tier before
  score to account for that.
