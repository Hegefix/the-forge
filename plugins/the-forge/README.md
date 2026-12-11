# The Forge

A workflow for running parallel Claude Code sessions. One lead session (the coordinator) hands tasks to parallel worker sessions, each in its own git worktree, tmux session and Terminal window. The coordinator decides what it can, batches the rest for one human, and keeps the decision log and the handover note. Optional helpers read the feeds, watch the MRs, clean up, watch the laptop's load and, if you keep a knowledge base, write the notes. The two that need a model, the comms watcher and the scribe, run one short headless `claude -p` pass at a time instead of a long session. The human answers decisions by id, tries every change by hand and reads its code before it goes to review.

## What's in the kit

| Part | What it is |
|---|---|
| [`coordinate-workers`](skills/coordinate-workers/SKILL.md) | Skill for the coordinator: workspace setup, launching workers, helpers, agent lifetime, delivery from Draft to merge, feature retrospectives, the tracker, decision classes, escalation batches, decision log, standing rules. |
| [`work-for-coordinator`](skills/work-for-coordinator/SKILL.md) | Skill for a worker: who decides what, how to ask, permission blocks, scarce resources, e2e scope, the delivery checklist (one MR per feature, Risk score, a short MR description, a self-review by reviewer subagents with one lens each, a `deferred.md` for work outside the task, walkthrough, review triage, merge train, ticket sign-off). |
| [`merge-train`](skills/merge-train/SKILL.md) | Skill: approved MRs land in the default branch one at a time. A worker merges the default branch into each and reports `ready: <sha>`; the coordinator merges and says "next". Stacks, tests that break only when two MRs meet, "needs rebase". |
| [`integration-build`](skills/integration-build/SKILL.md) | Skill: all open MRs in one local branch for a demo or a QA build, with a `conflicts.md` the merge train replays later. Never pushed. |
| [`qa-handoff`](skills/qa-handoff/SKILL.md) | Skill: a "How to test" per ticket from its acceptance criteria (the MR's decisions win), shared-account limits, ticket moves, one build note. |
| [`qa-run`](skills/qa-run/SKILL.md) | Skill for a tester on a Mac: tickets and a build tested on iOS simulators and Android emulators, a PASS / FAIL / BLOCKED table with evidence and a draft tracker comment per ticket (posted only on the tester's "post"), regression runs, a per-project config, Mac setup guide and small scripts. Testers: install qa-kit instead. |
| [`review-loop`](skills/review-loop/SKILL.md) | Skill for our own MRs: triage reviewer threads, fix, reply with the commit, resolve only what we answered, ask again, split MRs between reviewers for a deadline. |
| [`review-round`](skills/review-round/SKILL.md) | Skill for someone else's MR: a `research` worker returns a verdict and a ready comment; a rebase or squash is compared with the reviewed diff before a new round. |
| [`browser-worker`](skills/browser-worker/SKILL.md) | Skill: browser work goes to one worker with the `browser` profile and a brief that names the sites and actions. The human signs in; no secrets, messages, purchases or deletions. |
| [`meeting-prep`](skills/meeting-prep/SKILL.md) | Skill: one page of facts with sources and five lines to say, and ticket drafts in another team's own format. Nothing is created before the human's OK. |
| [`launch-worker.sh`](skills/coordinate-workers/scripts/launch-worker.sh) | Creates the worktree and branch, starts the worker in tmux with its brief and permission profile (adding `--chrome` for `browser`), and opens a Terminal window. |
| [`close-worker.sh`](skills/coordinate-workers/scripts/close-worker.sh) | Closes a worker: its Terminal window, then its tmux session. |
| [`workspace-claude-md.md`](skills/coordinate-workers/templates/workspace-claude-md.md) | The workspace `CLAUDE.md`: settings and the rules that bind workers too. Every worker and helper loads it on every turn, so it stays short. |
| [`coordinator.md`](skills/coordinate-workers/templates/coordinator.md) | The coordinator's own rules, copied to `coordination/coordinator.md` and read only by the coordinator: helpers, models per role, token budget, chat hours, native builds, standing rules. |
| [`launch-gated.sh`](skills/coordinate-workers/scripts/launch-gated.sh) | `launch-worker.sh` behind the token budget: refuses on RED, a big model on YELLOW, or too many big-model workers. |
| [`handover.md`](skills/coordinate-workers/templates/handover.md), [`decision-log.md`](skills/coordinate-workers/templates/decision-log.md), [`worker-brief.md`](skills/coordinate-workers/templates/worker-brief.md), [`retrospective.md`](skills/coordinate-workers/templates/retrospective.md) | The coordination files, the brief every worker starts from, and the brief for a feature's retrospective. |
| [`permission-profiles/`](skills/coordinate-workers/templates/permission-profiles/README.md) | Deny-rule settings files: `research`, `code`, `device`, `browser` for workers, `watcher` for helpers. |
| [`tools/`](skills/coordinate-workers/templates/tools/README.md) | Helpers, each optional and independent: an event inbox (one waiter for every helper, durable timers, an observational hook for blocked workers), the comms watcher (headless passes on a schedule, digest files, a shell check that every conversation with news was read), MR watch, janitor, load check, token meter (weekly budget gate), e2e runner, tracker helper (Markdown to ADF checkboxes), and the scribe for teams that keep an LLM wiki or knowledge base (a gate with no model, a headless pass only when the decision log grew, `save.sh` for notes). Settings in each helper's `config.json`. |
| [`examples/module-boundaries/`](skills/coordinate-workers/templates/examples/module-boundaries/README.md) | Optional example: lint rules that keep modules from importing each other's internals, and pages from importing pages. |

## Needs

Install with `claude plugin install the-forge@hegefix`. macOS with Terminal, `tmux`, `git`, `jq` and Claude Code. The inbox (bridge, waiter and timers) needs `python3` 3.9+, and so does the blocked-worker hook that every permission profile runs in each worker session (it does nothing when the inbox isn't copied). The comms watcher and the scribe need `python3` 3.9+ and Claude Code's headless mode (`claude -p`; tested with 2.1.317); the comms watcher's git hosting to-dos, the janitor, MR watch and the inbox's MR timers need `glab` (GitLab); the e2e runner needs Maestro; the scribe needs notes it can write to. Workers use `ListAgents` and `SendMessage` to talk to the coordinator. A browser worker needs Claude in Chrome.

## How to start

1. Make a workspace folder that holds your repos (or links to them). It is not a repo itself.
2. Start Claude Code there with a fixed session name, for example `claude --name coordinator`, and ask it to set up the workspace with the `coordinate-workers` skill. On the first run it:
   - writes the workspace `CLAUDE.md` from the template and asks you only for the settings without a default;
   - creates `coordination/handover.md` and `coordination/decision-log.md`;
   - copies the permission profiles to `coordination/permission-profiles/` and fills in your MCP server names with you;
   - copies the helpers you want to `coordination/tools/`, fills in the comms watcher's and the scribe's `config.json` with you, runs their self-checks, and tries the janitor in dry-run mode. The scribe is optional: take it only if you keep an LLM wiki or knowledge base (an MCP server such as an Obsidian vault). Without it, the coordinator keeps the decision log and refreshes the handover note itself.
3. Give it a task. It writes a brief, picks the profile from the task type, and launches a worker in its own worktree and Terminal window.
4. Answer its decision batches by id ("D-3 ok, D-4 alt"). Approve a recurring answer as a standing rule when it proposes one.
5. When your context gets large, start a fresh coordinator with the same session name. It takes over from the handover note.

## Workspace layout

```
<workspace>/
  CLAUDE.md                      settings and shared rules (loaded by every session)
  coordination/
    coordinator.md               the coordinator's own rules (read only by the coordinator)
    handover.md                  takeover steps, state, live workers, gotchas
    decision-log.md              every B, C and D decision, results, root causes
    permission-profiles/         research.json, code.json, device.json, browser.json, watcher.json
    tools/                       the helpers you picked: inbox/, comms-watch/, mr-watch/, janitor/,
                                 load-check/, token-meter/, e2e/, tracker/, scribe/ (optional)
  .worktrees/<repo>/<task>/      one per worker
  .evidence/<task>/              MR description drafts, walkthroughs, screenshots, test results, deferred.md
  .evidence/<feature>/retro.md   a feature's retrospective
  <repo>/ …
```
