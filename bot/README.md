R1-fast-mempool: R1-fast + đọc mempool (giao dịch pending). PAPER ONLY: no wallet, no keys, read-only RPC/WSS.
Rule R1 identical to r1-paper / r1-fast. Only change: fill block can be N+1 instead of N+2 when the triggering tx was seen
pending before head N (see bot.py docstring + mempool.py).
start: ./start.sh (or ./keepalive.sh, idempotent) | stop: ./stop.sh | report: python3 daily_report.py [--hours 24] [--offline]
tests (offline): python3 tests/test_exits.py ; python3 -m unittest discover -s tests -p "test_[dcm]*.py"
  (test_mempool.py: simulation vs real mined swaps, exit N+1 path, entry N+1 rules, replay; tests/build_sim_fixtures.py refetches)
files: state.json, pending.json, evals.jsonl, equity.jsonl, latency.jsonl, dashboard.json (+ 'mempool' block), bot.log, stdout.log
pm2 name: r1-fast-mempool. Mempool WS: wss://bsc.publicnode.com (failover wss://bsc-rpc.publicnode.com), separate from heads/logs WS.
Optional tracker SSE: CFG mp_tracker_sse=True + mp_tracker_sse_url (OFF; used only if txs carry from/input/gas/nonce).
New-pair discovery over WebSocket (scan_ws=True): the heads/logs Feed also subscribes eth_subscribe logs (address = Pancake V2 factory,
  topic PairCreated) and pushes pairs through the same filters/pending entry as scan() (bot.ingest_pair_log; thread 'pairs-ws').
  HTTP scan() stays as initial backfill + gap catch-up (runs right after each WS (re)subscribe/disconnect), every scan_sec_ws=60 s while the
  pair subscription is healthy, scan_sec_http=15 s otherwise. removed:true (reorg) logs are ignored; a pair found by both paths is handled once.
  Counters pairs_new_ws / pairs_new_http / pairs_dup_ws (+ dashboard.json 'pair_discovery'). Set scan_ws=False for the old HTTP-only behaviour.
  tests: python3 -m unittest tests/test_ws_pairs.py ; live probe: python3 tests/live_ws_pairs_probe.py 75
