# Synthetic cassettes

Hand-written for `render-queue/tests/test_onshape_client.py`. **None of these were recorded from
Onshape**, every file says `"synthetic": true`, and all ids are fake. They test the client's
bookkeeping (ledger, cap, redirects, cache, polling), not Onshape's real response shapes.

Real cassettes come from spikes S4 and S5, go in a sibling folder (for example
`fixtures/cassettes/s4/`), set `"synthetic": false`, and must have keys scrubbed. The format is
described in `render-queue/tests/cassette.py`.
