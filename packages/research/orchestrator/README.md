# @research-copilot/dsh-rc-orchestrator

> ⚑ D:5/CHINA FLAG: host is DeepSeek Harness (DeepSeek AI, MIT). ⚠ COMPLIANCE REVIEW: derivative software. Subject to Legal/Export Compliance approval.

Thin dsh host adapter over the research-core runtime (`research-copilot/research-core`, reached through the `mcp__rc__rc_*` tools). research-core owns the stage graph, gates, checkpoints, and pipelines and writes their state under `<workspace>/.rc/`; this plugin only reads those files and connects them to the host.

| Function | How |
|---|---|
| Job bridge | A tool result reporting a running pipeline (`rc_pipeline_start`, `rc_reason` past its wait: `status: running` + `status_file`) becomes an owned `rc-pipeline` job. The job polls `.rc/pipelines/<PL-id>.json`, mirrors its progress line, and settles with the pipeline summary (completion notice via `dsh-tool-jobs`). Killing the job writes research-core's `<PL-id>.cancel` marker. A pipeline with no status change for `staleAfterMs` fails as stalled. |
| State card | Runtime context `rc:state-card` (order 130): the active run's `.rc/runs/<id>/card.md`, this session's running pipelines, and a pending handoff addressed to the session's mode. Empty outside a research workspace. |
| Run record | `rc/run` and `rc/pipeline` log-only session events, folded into the client-visible `rcRun` projection (latest run summary + last 20 pipelines) for the Web UI and resumed sessions. |
| Stop reminder | When an `rc-*` preset agent is about to end its turn while its run's stage is active (no submit/propose/checkpoint this turn, no running pipeline, no pending checkpoint), it is steered once with the next actions. Capped per stage round. |
| Turn hold | When the agent is about to end its turn while one of the session's pipelines runs, the turn stays open (the conversation keeps showing work in progress) until a pipeline settles, new input reaches the inbox, the turn is stopped, or `holdMaxMs` passes. A settled pipeline is waited through the job registry (so no separate completion notice follows) and its outcome is steered back, and the agent continues in the same turn. Stopping the turn leaves the pipeline running; it then reports through the normal completion notice. |
| Answer contract | A `rc_answer` result with `needs_revision` (verified tier, too many unsupported sentences) is remembered; when the agent tries to end its turn without re-checking, it is steered once with the unsupported sentences and asked for `rc_answer(..., revision=1)`. |
| Repeat guard | Identical calls (same tool and arguments) that keep failing are denied with the last structured error: input/schema/code after `repeatFailureLimit` failures, transient after one more, fatal after one. Scope `mcp` (default), `rc`, or `off`. |

The workspace of a session is the last absolute `workspace` argument it passed to an `rc_*` tool, else the session cwd.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `pollIntervalMs` | 2000 | Status-file polling interval |
| `staleAfterMs` | 1800000 | Stalled-pipeline threshold |
| `cancelGraceMs` | 60000 | Wait for research-core to confirm a cancel |
| `stateCardMaxChars` | 3200 | State-card cap |
| `stopReminder` | true | Enable the stop reminder |
| `maxRemindersPerStage` | 2 | Reminders per run stage round |
| `holdTurn` | true | Keep the turn open while the session's pipelines run |
| `holdMaxMs` | 21600000 | Longest hold before the turn closes and the pipeline reports by itself |
| `repeatGuard` | `mcp` | `rc` \| `mcp` \| `off` |
| `repeatFailureLimit` | 2 | Identical failures before refusal |

## Tests

`tests/*.spec.ts` (vitest) cover the file helpers, projection fold, repeat guard, and the plugin's listeners against a fake host: job bridging and settlement, cancellation, run recording, refusals, reminders, and the turn hold (`tests/hold.spec.ts`).
