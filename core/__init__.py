"""AutoLearn Pro core package (R5 decoupling).

Generic learning core, split out of bin/autolearn.py so the executor no
longer hard-codes any domain:

  ioutil         paths + JSON/hash IO (shared by executor, adapters, core)
  research_tools live no-key search / fetch / generic claim extraction
  domain         adapter registry + interface (plugin seam, generic fallback)
  model_adapter  model-call seam: driver adapter + local/free table model
  naming         knowledge-id namespacing by step type (R5 task 4b)
  hostcap        host capability probing + run-mode derivation (R5 task 2)
  kpack          portable knowledge packages: export/import/verify (R5 task 3)

Nothing in this package imports bin/autolearn.py or any domain adapter.
Domain adapters import only `core.*`. The executor imports `core.*` and
keeps the run loop, the knowledge store, the CLI and the immunity wiring.
"""
