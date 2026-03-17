# CLAUDE.md

## Project Overview

**Leanbot** — Agentic proof generation in Lean 4.

Given a proposition or theorem stated in natural language, leanbot spawns 3 independent agents that attempt to prove it in Lean 4. Each agent uses a different tactic strategy (simp, induction, decide), producing diverse proof attempts in parallel. Proved theorems are saved to a growing library.

## Core Concepts

- **Natural-language input**: Users describe a theorem in plain English; Claude translates it into a Lean 4 proof goal.
- **Parallel agents**: 3 agents work independently with different strategies (simp-first, induction-first, decide/omega-first).
- **Meetings**: Triggered after 3 consecutive failures. All agents share state, Claude synthesizes insights, and new direction is injected.
- **Theorem library**: Proved theorems accumulate in `Library/Generated.lean` with metadata in `Library/index.json`.
- **Iterative generation**: `generate` mode asks Claude to suggest theorems, then proves them one by one.

## Tech Stack

- **Lean 4** (v4.28.0) for theorem statements and proof verification
- **Python 3** orchestrator (`leanbot.py`) using the Anthropic SDK
- **Claude API** (claude-sonnet-4-20250514) for proof generation and theorem translation

## Repository Layout

```
leanbot.py              — orchestrator: agents, meetings, library, CLI
lakefile.lean           — Lean 4 build config
lean-toolchain          — pinned toolchain (v4.28.0)
Leanbot.lean            — Lean entrypoint
Library/
  Generated.lean        — auto-generated theorem library
  index.json            — metadata index
requirements.txt        — anthropic SDK
demo_results.txt        — sample run output
```

## Commands

```bash
lake build                                          # build Lean project
python3 leanbot.py prove "your theorem"             # prove one theorem
python3 leanbot.py generate 10                      # generate 10 theorems
python3 leanbot.py generate 5 --topic "lists"       # focused generation
python3 leanbot.py library                          # show library status
```
