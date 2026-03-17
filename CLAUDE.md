# CLAUDE.md

## Project Overview

**Leanbot** — Agentic proof generation in Lean 4.

Given a proposition or theorem stated in natural language, leanbot spawns N independent agents that attempt to prove it in Lean 4. Each agent uses a randomized "seed" that biases the direction/strategy it pursues, producing diverse proof attempts in parallel.

## Core Concepts

- **Natural-language input**: Users describe a proposition or theorem in plain English; the system translates it into a Lean 4 proof goal.
- **Parallel agents**: N agents work independently, each with a different strategic seed so they explore distinct parts of the proof space.
- **Meetings**: Agents are brought together in a "meeting" when:
  1. An agent makes a large discovery (a key lemma, a breakthrough step).
  2. One or more agents are stuck and cannot make further progress.
  During a meeting, agents share state, insights, and partial results so they can realign and continue.

## Tech Stack

- **Language**: Lean 4
- **Build**: Lake (Lean 4 build system)

## Repository Layout

```
lakefile.lean        — build configuration
lean-toolchain       — pinned Lean 4 toolchain version
Leanbot/             — source code
```

## Development

```bash
lake build           # build the project
lake env printPaths  # show Lean environment paths
```
