# Synthetic binary CSV sample

`mapped_bits_rtd_bv.csv` contains three invented board-code/valve-marker rows for
the retired CSV player. It contains no recorded operating data and is not accepted by the
synchronized recorded-temperature workflow. It is never auto-loaded.

Use the source procedure, matching measurement CSV and optional accelerated
procedure described in [SCHEDULING.md](../../SCHEDULING.md). The only active
scheduling implementation is `src/scheduler/` with `SyncSchedulingManager`.
