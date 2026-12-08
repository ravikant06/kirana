-- K5: the trace of the request that wrote each outbox row, as a W3C traceparent
-- ("00-<32 hex trace id>-<16 hex span id>-<2 hex flags>", 55 characters). The relay sends the
-- event inside that trace, so the consumer's log lines share the request's trace id.
-- Nullable: rows written before K5, and rows written outside any trace, have none.
-- Additive (K3): old pods keep working while new ones run this.
ALTER TABLE outbox ADD COLUMN traceparent VARCHAR(55);
