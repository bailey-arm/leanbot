# Leanbot

Agentic proof generation in Lean 4.

## What is this?

Leanbot takes a proposition or theorem described in natural language and attempts to prove it automatically using multiple AI agents working in parallel.

Each agent is initialised with a different random seed that steers its proof strategy, so the agents explore diverse regions of the proof space simultaneously. When an agent makes a significant discovery — or gets stuck — a **meeting** is triggered: agents share their progress, exchange partial results, and realign before continuing.

## Key ideas

| Concept | Description |
|---------|-------------|
| **Natural-language input** | State your theorem in plain English; leanbot translates it into a Lean 4 proof goal. |
| **Parallel exploration** | N independent agents search for a proof concurrently, each biased by a unique seed. |
| **Meetings** | Collaborative sync points triggered by breakthroughs or stalls, letting agents pool knowledge. |

## Getting started

### Prerequisites

- [Lean 4](https://leanprover.github.io/lean4/doc/setup.html) (via `elan`)

### Build

```bash
lake build
```

## License

TBD
