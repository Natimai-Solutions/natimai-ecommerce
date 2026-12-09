### Fixed

- Outbox: the one-shot poller (`--mode once`, or `--max-events`) delivered
  only the first event of a batch and then failed on the next one; it now
  delivers the whole batch. The continuous service, which takes one event at
  a time, was not affected.
