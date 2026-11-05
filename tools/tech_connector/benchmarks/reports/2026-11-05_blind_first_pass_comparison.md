# Blinded first-pass comparison smoke test

Date: 2026-11-05

This smoke test exercised the candidate-blind code-agent harness against the
held-out `dcc_falsey_result` task. Both agents received fresh copies of the same
seed files and prompt. The hidden evaluator was materialized only after each
agent stopped. Candidate IDs were generated before unblinding.

## Results

| Candidate | Unblinded agent | Model route | Status | Hidden assertions | Score | Wall time | Input tokens | Output tokens | Tool/command calls |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `candidate_2c5ed9bf81765b05` | Tech Connector | `qwen2.5-coder:14b` | `symbol_repair_stalled` | 4/12 | 45/100 | 181.06 s | unavailable | unavailable | 0 |
| `candidate_77f510ad151c6ea7` | Codex CLI | authenticated `default` | `ok` | 12/12 | 100/100 | 47.49 s | 95,980 | 796 | 8 |

Tech Connector used its constrained raw-reasoning lane: registered whole-solution
compilers were disabled, the workflow had one outer implementation attempt, and
the corrected harness allowed exactly one model repair candidate. Planning and
contract extraction identified the falsey-result requirement correctly, but the
model returned an implementation equivalent to the known-bad truthiness check.
The workflow rejected that response rather than accepting an unchanged patch.

Codex completed the same task under the first-pass prompt constraint and passed
all hidden assertions. Its route reported only `default`; this report does not
infer the undisclosed underlying model.

## Interpretation

This is a real directional result, not a leaderboard. One task and one repetition
cannot establish general quality or latency. The two adapters also expose
different telemetry: Tech Connector's failed workflow did not report aggregate
token counts, while Codex reported turn usage. The first Codex launch was excluded
because the restricted process boundary blocked its cloud socket with Windows
error 10013; the eligible attempt was rerun with authenticated network access.

The result identifies a concrete next target: improve local exact-owner synthesis
so a correctly extracted behavioral contract reliably becomes a materially
different first candidate. The ordinary repair-enabled Tech Connector lane was
not measured in this smoke test.
