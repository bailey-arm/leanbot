# Leanbot

Agentic proof generation in Lean 4.

## What is this?

Leanbot takes a proposition or theorem described in natural language and attempts to prove it automatically using multiple AI agents working in parallel.

Each agent is initialised with a different strategic seed (simplification, induction, decision procedures) so the agents explore diverse regions of the proof space simultaneously. When an agent gets stuck, a **meeting** is triggered: agents share their progress, Claude synthesizes insights, and all agents receive new direction before continuing.

Proved theorems are automatically saved to a growing **theorem library** — a verified `.lean` file that compiles with the Lean 4 compiler.

## Key ideas

| Concept | Description |
|---------|-------------|
| **Natural-language input** | State your theorem in plain English; leanbot translates it into a Lean 4 proof goal. |
| **Parallel exploration** | 3 independent agents search for a proof concurrently, each with a different tactic strategy. |
| **Meetings** | Collaborative sync points triggered when agents stall (3+ consecutive failures). Agents pool knowledge and get AI-synthesized insights. |
| **Theorem library** | Every proved theorem is saved to `Library/Generated.lean` — a growing, compiler-verified collection. |
| **Iterative generation** | In `generate` mode, the AI suggests new theorems and proves them one by one, building a library autonomously. |

## Getting started

### Prerequisites

- [Lean 4](https://leanprover.github.io/lean4/doc/setup.html) (via `elan`)
- Python 3.10+
- Anthropic API key

### Setup

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY="your-key-here"
lake build
```

## Usage

### Prove a single theorem

```bash
python3 leanbot.py prove "for all natural numbers n, zero plus n equals n"
```

### Generate a theorem library

Autonomously generate and prove N theorems:

```bash
python3 leanbot.py generate 10
python3 leanbot.py generate 5 --topic "list operations"
python3 leanbot.py generate 20 --topic "natural number arithmetic"
```

### View the library

```bash
python3 leanbot.py library
```

## How it works

```
User input (natural language)
    │
    ▼
NL → Lean 4 translation (Claude API)
    │
    ▼
┌─────────────────────────────────────────┐
│  Agent 0 (simp)     ●  working         │
│  Agent 1 (induction) ●  working         │
│  Agent 2 (decide)    ▲  stuck → MEETING │
└─────────────────────────────────────────┘
    │                         │
    │   ┌─────────────────┐   │
    └──►│ Meeting: share   │◄──┘
        │ state, synthesize│
        │ new directions   │
        └─────────────────┘
    │
    ▼
Proof validated by `lean` compiler
    │
    ▼
Saved to Library/Generated.lean
```

1. **Translate**: Claude converts natural language to a Lean 4 `theorem` statement.
2. **Spawn agents**: 3 agents launch in parallel, each with a different tactic bias:
   - **simp**: prefers `simp`, `simp_all`, `rfl`, simplification lemmas
   - **induction**: prefers structural induction with `case` matching
   - **decide**: prefers `omega`, `decide`, `norm_num`, `ring`
3. **Iterate**: Each agent generates a proof, validates with `lean`, and iterates on errors (up to 10 attempts).
4. **Meetings**: After 3 consecutive failures, an agent triggers a meeting. All agents' state is collected, Claude synthesizes insights, and new direction is injected into each agent.
5. **Save**: The first verified proof wins. It's saved to the theorem library with metadata.

## Project structure

```
leanbot.py              — Python orchestrator (agents, meetings, library, CLI)
lakefile.lean           — Lean 4 build configuration
lean-toolchain          — Pinned Lean 4 version (v4.28.0)
Leanbot.lean            — Lean entrypoint
Library/
  Generated.lean        — Auto-generated theorem library (compiler-verified)
  index.json            — Metadata index of all proved theorems
requirements.txt        — Python dependencies (anthropic SDK)
demo_results.txt        — Sample run results
```

## Demo results

| Theorem | Winner | Attempts | Meetings |
|---------|--------|----------|----------|
| `∀ n, 0 + n = n` | simp, attempt 1 | 1 | 0 |
| `l.reverse.reverse = l` | decide, attempt 1 | 1 | 0 |
| `a * (b + c) = a * b + a * c` | simp, attempt 1 | 1 | 0 |
| `∀ n, ∃ m, m > n` | simp, attempt 2 | 2 | 0 |
| `f injective → f(n) ≥ n` | none (too hard) | 30 | **7 meetings** |

## License

TBD
