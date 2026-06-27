# 0011. Request logging off the request path

**Status:** Accepted

## Context

Every response is logged as one JSON line, because those lines are the record
of what the system showed and why. Formatting JSON and writing it to stdout in
the request thread puts the latency of the log pipe or file on every request.
On a congested node that is a source of tail latency the service does not
control.

## Decision

The root logger has a single `QueueHandler`. The request thread copies the
record, merges its message, and puts it on an in-memory queue. A
`QueueListener` thread formats it as JSON and writes it to stdout. Structured
fields and exception information survive the hand-off. The listener stops
cleanly at process exit, and `flush_logging()` drains the queue on demand.

## Alternatives considered

- **Synchronous logging.** Simple, and correct for low-volume services.
- **Sampling request logs.** Cuts the cost but loses the complete record the
  feedback loop depends on.
- **An external log shipper reading files.** Moves the formatting cost
  elsewhere but still needs the write on the request path.

## Consequences

- Logging cost leaves the request path; together with the ASGI middleware this
  took median latency from about 3.8 ms to 3.0 ms.
- If the process is killed without a clean shutdown, lines still in the queue
  are lost.
- The queue is unbounded. Under a sustained overload it grows rather than
  blocking requests, which is the trade I want, but its size is worth
  monitoring.
