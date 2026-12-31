# beancount-provenance

Two pre-commit hooks for Beancount ledgers:

- **`check-beancount-provenance`** fails if a **ledger gains a transaction nobody can trace**:
  one with no `script` metadata naming what wrote it, no payee, or no narration.
- **`check-beancount-invariants`** fails if the ledger breaks one of three structural rules
  (see [Invariants](#invariants)).

Most ledgers carry a historical backlog of such entries, so the gate does not demand zero.
The ledger declares its backlog and the count may only shrink:

```beancount
2026-10-31 custom "wnd-baseline" "provenance" "17"
2026-10-31 custom "wnd-baseline" "payee" "1"
2026-10-31 custom "wnd-baseline" "narration" "0"
```

## Rules

- **Provenance** is a non-empty `source` (the document an entry came from) or `script` (the
  importer, tool or agent that wrote it). `created_at` alone is a timestamp, not an origin.
- **`legacy` is the explicit unknown.** A backfill that finds no evidence of an entry's
  origin writes `source: "legacy"`. That is neither a gap nor provenance: it is counted as
  its own `legacy` metric, whose undeclared baseline is 0, so the default can only fail.
- **Balance assertions too.** A `balance` with no `source`/`script` is counted as its own
  `balance` metric (undeclared baseline 0, like `legacy`); the backfill stamps them as well.
  `pad` directives are exempt: they are derived from the assertion that follows them.
- **Every entry names its writer.** A transaction or `balance` with a real `source` but no
  `script` is counted as `unscripted` (undeclared baseline 0). The `source` says where the
  data came from; `script` says what wrote the entry: an importer's file name, an agent
  (`script: "claude-code"`), or `script: "manual"` when a person typed it. `script` alone
  passes. Older entries are held by the declared count, never exempted by date. This
  replaced `agent_unscripted` in v0.8.0, which saw only a `source` naming a known agent.
- **Per transaction**, not per posting.
- **Only pad-generated `P` transactions are exempt.** The ones beancount generates from a
  `pad` carry no metadata of their own; the `balance` assertion behind them is what has a
  source. A `P` transaction written in a ledger file counts like any other.
- **The gate passes only when every count equals its baseline.** Growth fails (a new gap).
  Slack fails too: a baseline above the count is room a new gap could spend unseen, so lower
  it in the same change. A missing baseline fails, with the lines to paste in `fix`.
- **A ledger that does not load exits 2**, never 0: "I could not look" is not a pass.

Known limit: a change that fixes one old gap and adds one new one nets to zero and passes.

## Invariants

`check-beancount-invariants` judges only what is written in the ledger, so its verdict can
change only with a commit: a commit-time gate, not a periodic sweep.

- **Cost basis.** An `Assets:` posting of a *security* bought at a price with no cost
  (`10 VWRL @@ 1000 GBP`) cannot yield a realised gain on sale; write `{}`. Currency-like
  commodities are exempt: a 3-letter ISO code, an operating currency, a well-known
  stablecoin, or a `commodity` whose `asset-class` names it crypto, stablecoin or fiat.
- **Currency constraint.** Every `Assets:`/`Liabilities:` `open` pins its commodities, so
  `bean-check` rejects a wrong-commodity posting.
- **One commodity per open leaf.** An open `Assets:`/`Liabilities:` account holds *and
  declares* at most one commodity; several make it a container with one leaf per commodity
  (the Beancount Cookbook's `Assets:US:ETrade:Cash USD` beside `Assets:US:ETrade:FB FB`).
  Closed accounts are out of scope. There is no dust threshold.

Each has a reviewed escape hatch, metadata carrying a free-text reason:
`ignore-for-cost-basis-check` on the transaction, `ignore-for-currency-constraint-check` and
`ignore-for-one-commodity-check` on the `open`. A ledger with no balance-sheet accounts exits 2.

## Usage

```yaml
repos:
  - repo: https://github.com/greenlight908/beancount-provenance
    rev: <commit sha>  # v0.8.0
    hooks:
      - id: check-beancount-invariants
      - id: check-beancount-provenance
```

In CI, run the same pinned hooks:
`uvx pre-commit run check-beancount-invariants --all-files` and the same for
`check-beancount-provenance`.

By hand: `check-beancount-invariants` or `check-beancount-provenance`, each taking
`[--ledger main.beancount]`. Output is JSON; exit 0 pass, 1 refused, 2 could not read the
ledger.

The hook runs in pre-commit's own environment, so a ledger that loads a custom plugin must
list it under the hook's `additional_dependencies`.

## Backfilling an existing ledger

`backfill-beancount-provenance` stamps every untraceable transaction from evidence it
records about itself, as the ledger declares in `.beancount-provenance.toml`:

```toml
[[backfill.rule]]
id = "rt-ticket"
when_any = ["cbdrt_id"]          # applies if any of these keys is present
match = "^RT\\d+$"               # optional regex on that key's value
source = "RT ticket {cbdrt_id}"  # template over the rule's own keys
script = "{imported_with_file}"  # optional; dropped if its key is absent
```

First match wins; no match (or no config) gives `source: "legacy"`. Every stamp adds
`provenance: "inferred <date> by beancount-provenance backfill rule <id>"`. It plans by
default and writes only with `--apply`; a blank `source`/`script` key already present is
refused for a human. Then set the `provenance` baseline to 0 and declare `legacy`,
and `unscripted` if any rule stamps a `source` with no `script`.

## Prior art

W3C PROV (`wasDerivedFrom`, `wasGeneratedBy`); the bookkeeping audit-trail requirement that
each entry trace to a source document; and ratcheted lint baselines (pyright, rubocop's
`.rubocop_todo.yml`) for the backlog.
