#!/usr/bin/env bash
# Nothing to undo: the record is parked on orders.v1-dlt, where it belongs (don't re-drive it: it
# would fail again). DeadLettersAppearing clears 15 min after the record arrived.
true
