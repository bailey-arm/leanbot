#!/usr/bin/env python3
"""Leanbot — Agentic proof generation in Lean 4.

Spawns N independent agents with different proof strategies,
validates against the Lean compiler, and triggers meetings
when agents get stuck or make breakthroughs.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

NUM_AGENTS = 3
MAX_ATTEMPTS = 10
STUCK_THRESHOLD = 3  # consecutive failures before requesting a meeting
MODEL = "claude-sonnet-4-20250514"

# ---------------------------------------------------------------------------
# Agent strategies — each biases the agent toward a different proof style
# ---------------------------------------------------------------------------

STRATEGIES = [
    {
        "name": "simp",
        "color": "\033[36m",  # cyan
        "prompt": (
            "You prefer simplification-based proofs. "
            "Try `simp`, `simp_all`, `simp [...]` with relevant lemmas, "
            "`rfl`, and `exact` as your primary tools. "
            "Fall back to other tactics only if simplification fails."
        ),
    },
    {
        "name": "induction",
        "color": "\033[35m",  # magenta
        "prompt": (
            "You prefer structural induction. Identify the right variable "
            "to induct on and apply `induction` early. Use `case` or `next` "
            "to handle each case. Combine with `simp` or `omega` to close goals."
        ),
    },
    {
        "name": "decide",
        "color": "\033[33m",  # yellow
        "prompt": (
            "You prefer decision procedures and automation. "
            "Try `decide`, `omega`, `norm_num`, `ring`, `linarith`, and `aesop` "
            "as your first approach. Keep proofs as short as possible."
        ),
    },
]

BASE_SYSTEM_PROMPT = """\
You are a Lean 4 proof assistant. Your job is to prove theorems in Lean 4 using tactic mode.

Rules:
- Output ONLY a complete, valid Lean 4 file. No explanation, no markdown fences, no commentary.
- The file must compile with `lean` directly (Lean 4, not Lean 3).
- Use `theorem` with the exact statement provided.
- Use tactic mode (`by`).
- Keep proofs minimal and correct.
- Do NOT use `sorry`.
- Do NOT import Mathlib (only standard library is available).

{strategy}
"""

# ---------------------------------------------------------------------------
# Display — live terminal UI with ANSI escape codes
# ---------------------------------------------------------------------------

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
GREEN = "\033[32m"
RED = "\033[31m"
BLUE = "\033[34m"
WHITE = "\033[37m"

STATUS_SYMBOLS = {
    "starting": f"{DIM}○{RESET}",
    "working": f"{BLUE}●{RESET}",
    "stuck": f"{RED}▲{RESET}",
    "meeting": f"{BOLD}◆{RESET}",
    "proved": f"{GREEN}✓{RESET}",
    "failed": f"{RED}✗{RESET}",
}


@dataclass
class AgentState:
    agent_id: int
    strategy_name: str
    color: str
    status: str = "starting"
    attempt: int = 0
    last_code: str = ""
    last_error: str = ""
    consecutive_failures: int = 0
    messages: list = field(default_factory=list)


@dataclass
class SharedState:
    agents: dict  # agent_id -> AgentState
    winner: tuple | None = None  # (agent_id, code)
    meeting_requested: bool = False
    meeting_in_progress: bool = False
    meeting_count: int = 0
    theorem_lean: str = ""
    theorem_nl: str = ""
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    meeting_barrier: asyncio.Barrier | None = None
    log_lines: list = field(default_factory=list)


_display_lines = 0


def render_display(state: SharedState):
    """Render the live status display."""
    global _display_lines

    # Move cursor up to overwrite previous render
    if _display_lines > 0:
        sys.stdout.write(f"\033[{_display_lines}A\033[J")

    lines = []
    w = 60
    lines.append(f"╔{'═' * w}╗")
    title = f"  LEANBOT — Proving theorem"
    lines.append(f"║{title:<{w}}║")
    # Show the lean statement (truncated)
    stmt = state.theorem_lean
    if len(stmt) > w - 4:
        stmt = stmt[: w - 7] + "..."
    lines.append(f"║  {DIM}{stmt}{RESET}{' ' * max(0, w - len(stmt) - 2)}║")
    lines.append(f"╠{'═' * w}╣")

    for aid in sorted(state.agents.keys()):
        a = state.agents[aid]
        sym = STATUS_SYMBOLS.get(a.status, "?")
        name = f"{a.color}{a.strategy_name:<12}{RESET}"
        attempt_str = f"attempt {a.attempt}/{MAX_ATTEMPTS}"
        status_str = a.status.upper()
        if a.status == "proved":
            status_str = f"{GREEN}{BOLD}PROVED!{RESET}"
        elif a.status == "stuck":
            status_str = f"{RED}STUCK{RESET}"
        elif a.status == "meeting":
            status_str = f"{BOLD}IN MEETING{RESET}"

        # Calculate visible width (without ANSI codes)
        raw_line = f"  Agent {aid} [{a.strategy_name:<12}] {a.status:1} {attempt_str}  {a.status.upper()}"
        pad = max(0, w - len(raw_line))
        line = f"  Agent {aid} [{name}] {sym} {attempt_str}  {status_str}"
        lines.append(f"║{line}{' ' * pad}║")

    lines.append(f"╠{'═' * w}╣")

    overall = "SEARCHING..."
    if state.winner:
        overall = f"{GREEN}{BOLD}PROOF FOUND (Agent {state.winner[0]}){RESET}"
    elif state.meeting_in_progress:
        overall = f"{BOLD}MEETING IN PROGRESS{RESET}"

    # Raw length for padding
    raw_footer = f"  Meetings: {state.meeting_count}  |  {overall}"
    footer = f"  Meetings: {state.meeting_count}  |  {overall}"
    raw_len = len(f"  Meetings: {state.meeting_count}  |  SEARCHING...")
    pad = max(0, w - raw_len)
    lines.append(f"║{footer}{' ' * pad}║")
    lines.append(f"╚{'═' * w}╝")

    # Recent log lines
    recent = state.log_lines[-NUM_AGENTS * 2:]
    for log in recent:
        lines.append(f"  {DIM}{log}{RESET}")

    output = "\n".join(lines) + "\n"
    sys.stdout.write(output)
    sys.stdout.flush()
    _display_lines = len(lines)


def log(state: SharedState, agent_id: int, msg: str):
    """Add a log line and re-render."""
    a = state.agents[agent_id]
    timestamp = time.strftime("%H:%M:%S")
    state.log_lines.append(f"[{timestamp}] Agent {agent_id} ({a.strategy_name}): {msg}")
    render_display(state)


# ---------------------------------------------------------------------------
# Lean validation
# ---------------------------------------------------------------------------

async def validate_lean(code: str, agent_id: int) -> tuple[bool, str]:
    """Write code to a temp file and validate with `lean`."""
    path = f"/tmp/leanbot_agent_{agent_id}.lean"
    with open(path, "w") as f:
        f.write(code)

    proc = await asyncio.create_subprocess_exec(
        "lean", path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    output = (stdout.decode() + "\n" + stderr.decode()).strip()
    success = proc.returncode == 0
    return success, output


# ---------------------------------------------------------------------------
# Code extraction
# ---------------------------------------------------------------------------

def extract_lean_code(text: str) -> str:
    """Extract Lean code from the model response."""
    # Try to extract from markdown fences first
    m = re.search(r"```(?:lean4?|)\n(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    # If no fences, treat entire response as code
    # Strip any leading/trailing prose lines that don't look like Lean
    lines = text.strip().split("\n")
    code_lines = []
    in_code = False
    for line in lines:
        if any(line.strip().startswith(kw) for kw in [
            "theorem", "lemma", "def", "import", "open", "namespace",
            "section", "variable", "#", "example", "--", "noncomputable",
        ]):
            in_code = True
        if in_code:
            code_lines.append(line)
    if code_lines:
        return "\n".join(code_lines).strip()
    return text.strip()


# ---------------------------------------------------------------------------
# Theorem translation (NL -> Lean 4)
# ---------------------------------------------------------------------------

async def translate_theorem(client: anthropic.AsyncAnthropic, nl: str) -> str:
    """Convert natural language to a Lean 4 theorem statement."""
    response = await client.messages.create(
        model=MODEL,
        max_tokens=300,
        messages=[
            {
                "role": "user",
                "content": (
                    "Convert the following to a Lean 4 theorem statement. "
                    "Output ONLY the single `theorem` line ending with `:= by sorry`. "
                    "No imports, no explanation. Use standard Lean 4 types (Nat, Int, List, etc). "
                    "Give the theorem a short descriptive name.\n\n"
                    f"{nl}"
                ),
            }
        ],
    )
    text = response.content[0].text.strip()
    # Clean up any markdown fences
    text = re.sub(r"```(?:lean4?|)\n?", "", text).strip()
    text = text.rstrip("`").strip()
    return text


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------

async def run_agent(
    client: anthropic.AsyncAnthropic,
    agent_id: int,
    strategy: dict,
    state: SharedState,
):
    """Run a single proof-search agent."""
    a = state.agents[agent_id]
    a.status = "working"
    log(state, agent_id, "Starting proof search")

    system = BASE_SYSTEM_PROMPT.format(strategy=strategy["prompt"])

    # Initial user message
    a.messages = [
        {"role": "user", "content": f"Prove the following theorem:\n\n{state.theorem_lean}"},
    ]

    for attempt in range(1, MAX_ATTEMPTS + 1):
        if state.cancel_event.is_set():
            return

        a.attempt = attempt
        render_display(state)

        # Call Claude
        try:
            response = await client.messages.create(
                model=MODEL,
                max_tokens=1024,
                system=system,
                messages=a.messages,
            )
            raw = response.content[0].text
        except Exception as e:
            log(state, agent_id, f"API error: {e}")
            await asyncio.sleep(2)
            continue

        code = extract_lean_code(raw)
        a.last_code = code
        log(state, agent_id, f"Attempt {attempt} — validating...")

        # Validate
        success, errors = await validate_lean(code, agent_id)

        if success:
            a.status = "proved"
            state.winner = (agent_id, code)
            state.cancel_event.set()
            log(state, agent_id, f"PROVED on attempt {attempt}!")
            return

        # Failed
        a.last_error = errors
        a.consecutive_failures += 1
        error_summary = errors[:300] if len(errors) > 300 else errors
        log(state, agent_id, f"Attempt {attempt} failed")

        # Append conversation for next attempt
        a.messages.append({"role": "assistant", "content": raw})
        a.messages.append({
            "role": "user",
            "content": (
                f"That proof failed with the following error:\n\n{error_summary}\n\n"
                "Please try a different approach."
            ),
        })

        # Check if stuck -> request meeting
        if a.consecutive_failures >= STUCK_THRESHOLD and not state.meeting_in_progress:
            a.status = "stuck"
            log(state, agent_id, f"Stuck after {a.consecutive_failures} failures — requesting meeting")
            await trigger_meeting(client, state)
            a.consecutive_failures = 0  # reset after meeting
            if state.cancel_event.is_set():
                return
            a.status = "working"

    # Exhausted attempts
    a.status = "failed"
    log(state, agent_id, "Exhausted all attempts")


# ---------------------------------------------------------------------------
# Meeting mechanism
# ---------------------------------------------------------------------------

_meeting_lock = asyncio.Lock()


async def trigger_meeting(client: anthropic.AsyncAnthropic, state: SharedState):
    """Run a meeting: collect all agents' state, build shared insight, inject back."""
    async with _meeting_lock:
        if state.cancel_event.is_set():
            return
        if state.meeting_in_progress:
            return

        state.meeting_in_progress = True
        state.meeting_count += 1

        # Mark all agents as in meeting
        for a in state.agents.values():
            if a.status not in ("proved", "failed"):
                a.status = "meeting"
        render_display(state)

        # Build meeting notes
        notes = ["=== MEETING NOTES ===\n"]
        notes.append("The agents are sharing their progress:\n")
        for aid in sorted(state.agents.keys()):
            a = state.agents[aid]
            notes.append(f"--- Agent {aid} (strategy: {a.strategy_name}) ---")
            notes.append(f"Attempts so far: {a.attempt}")
            if a.last_code:
                code_preview = a.last_code[:500]
                notes.append(f"Last proof attempt:\n{code_preview}")
            if a.last_error:
                err_preview = a.last_error[:300]
                notes.append(f"Last error:\n{err_preview}")
            notes.append("")

        notes.append(
            "Based on what the other agents have tried, adjust your strategy. "
            "Avoid repeating approaches that already failed. "
            "Consider combining insights from the different attempts."
        )

        meeting_msg = "\n".join(notes)

        # Ask Claude to synthesize meeting insights
        try:
            synthesis = await client.messages.create(
                model=MODEL,
                max_tokens=500,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            f"You are coordinating a meeting between {NUM_AGENTS} proof agents. "
                            f"They are trying to prove:\n{state.theorem_lean}\n\n"
                            f"{meeting_msg}\n\n"
                            "Provide a brief (3-4 sentences) synthesis of what has been tried, "
                            "what went wrong, and suggest a new direction each agent should try. "
                            "Be concrete and specific about Lean 4 tactics."
                        ),
                    }
                ],
            )
            insight = synthesis.content[0].text
        except Exception:
            insight = meeting_msg

        # Inject meeting insight into each agent's conversation
        for a in state.agents.values():
            if a.status not in ("proved", "failed"):
                a.messages.append({
                    "role": "user",
                    "content": (
                        f"[MEETING INSIGHT]\n{insight}\n\n"
                        "Now try again with a fresh approach based on these insights."
                    ),
                })

        log_line = f"Meeting #{state.meeting_count} completed — insights shared"
        state.log_lines.append(f"  [{time.strftime('%H:%M:%S')}] MEETING: {log_line}")

        state.meeting_in_progress = False
        # Restore working status
        for a in state.agents.values():
            if a.status == "meeting":
                a.status = "working"
        render_display(state)


# ---------------------------------------------------------------------------
# Theorem library — accumulates proved theorems into a .lean file
# ---------------------------------------------------------------------------

LIBRARY_DIR = Path(__file__).parent / "Library"
LIBRARY_FILE = LIBRARY_DIR / "Generated.lean"
LIBRARY_INDEX = LIBRARY_DIR / "index.json"


def init_library():
    """Ensure the library directory and files exist."""
    LIBRARY_DIR.mkdir(exist_ok=True)
    if not LIBRARY_FILE.exists():
        LIBRARY_FILE.write_text(
            "-- Leanbot Generated Theorem Library\n"
            "-- Auto-generated proofs verified by the Lean 4 compiler\n\n"
        )
    if not LIBRARY_INDEX.exists():
        LIBRARY_INDEX.write_text("[]")


def load_library_index() -> list[dict]:
    """Load the library index."""
    init_library()
    return json.loads(LIBRARY_INDEX.read_text())


def save_to_library(
    theorem_nl: str,
    theorem_lean: str,
    proof_code: str,
    agent_strategy: str,
    attempts: int,
    meetings: int,
):
    """Save a proved theorem to the library."""
    init_library()

    # Extract just the theorem name
    name_match = re.match(r"theorem\s+(\w+)", theorem_lean)
    theorem_name = name_match.group(1) if name_match else "unknown"

    # Append to the .lean file
    with open(LIBRARY_FILE, "a") as f:
        f.write(f"-- NL: {theorem_nl}\n")
        f.write(f"-- Proved by: {agent_strategy} agent | "
                f"attempts: {attempts} | meetings: {meetings}\n")
        f.write(proof_code + "\n\n")

    # Update index
    index = load_library_index()
    index.append({
        "name": theorem_name,
        "nl": theorem_nl,
        "lean": theorem_lean,
        "strategy": agent_strategy,
        "attempts": attempts,
        "meetings": meetings,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    LIBRARY_INDEX.write_text(json.dumps(index, indent=2))

    return theorem_name


def get_library_summary() -> str:
    """Get a summary of all proved theorems for context."""
    index = load_library_index()
    if not index:
        return "No theorems proved yet."
    lines = []
    for entry in index:
        lines.append(f"- {entry['name']}: {entry['nl']}")
    return "\n".join(lines)


def print_library_status():
    """Print the current library status."""
    index = load_library_index()
    print(f"\n{BOLD}📚 THEOREM LIBRARY{RESET}")
    print(f"  File: {LIBRARY_FILE}")
    print(f"  Theorems: {len(index)}\n")
    if index:
        for i, entry in enumerate(index, 1):
            print(f"  {GREEN}✓{RESET} {i}. {BOLD}{entry['name']}{RESET}")
            print(f"    {DIM}{entry['nl']}{RESET}")
            print(f"    {DIM}proved by {entry['strategy']} | "
                  f"{entry['attempts']} attempts | "
                  f"{entry['meetings']} meetings | "
                  f"{entry['timestamp']}{RESET}")
    print()


# ---------------------------------------------------------------------------
# Theorem generation — ask Claude to suggest new theorems
# ---------------------------------------------------------------------------

async def generate_theorem_ideas(
    client: anthropic.AsyncAnthropic,
    existing_summary: str,
    failed_summary: str,
    count: int = 1,
    topic: str | None = None,
) -> list[str]:
    """Ask Claude to suggest new theorems to prove."""
    topic_hint = ""
    if topic:
        topic_hint = f"Focus on theorems related to: {topic}\n"

    failed_hint = ""
    if failed_summary:
        failed_hint = (
            f"\nTheorems that were TOO HARD and could not be proved "
            f"(do NOT suggest similar ones):\n{failed_summary}\n"
        )

    response = await client.messages.create(
        model=MODEL,
        max_tokens=1000,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Suggest {count} mathematical theorem(s) that can be stated and "
                    f"proved in Lean 4 using ONLY the standard library (no Mathlib).\n\n"
                    f"IMPORTANT CONSTRAINTS:\n"
                    f"- Theorems must be provable with basic tactics: simp, induction, "
                    f"  omega, decide, rfl, exact, intro, cases, constructor, apply.\n"
                    f"- Use only standard types: Nat, Int, Bool, List, Option, Prop.\n"
                    f"- Avoid anything requiring division, modular arithmetic, or Finset.\n"
                    f"- Good examples: properties of addition/multiplication, list operations "
                    f"  (append, reverse, length, map, filter), boolean logic, basic "
                    f"  existential/universal statements, function composition.\n"
                    f"- Each theorem should be provable in ~1-5 lines of tactics.\n\n"
                    f"{topic_hint}"
                    f"Already proved (avoid duplicates):\n{existing_summary}\n"
                    f"{failed_hint}\n"
                    f"Output each theorem as a single line of natural language. "
                    f"No numbering, no explanation, no bullets. One theorem per line."
                ),
            }
        ],
    )
    text = response.content[0].text.strip()
    ideas = [line.strip().lstrip("0123456789.-) ") for line in text.split("\n") if line.strip()]
    # Filter out empty lines after stripping
    ideas = [i for i in ideas if i]
    return ideas[:count]


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------

async def prove_theorem(theorem_nl: str, client: anthropic.AsyncAnthropic) -> dict | None:
    """Attempt to prove a single theorem. Returns result dict or None."""
    global _display_lines
    _display_lines = 0

    print(f"\n{BOLD}LEANBOT{RESET} — Agentic Proof Generation in Lean 4\n")
    print(f"  Input: {theorem_nl}")
    print(f"  Agents: {NUM_AGENTS}")
    print(f"  Max attempts per agent: {MAX_ATTEMPTS}\n")

    # Translate NL to Lean 4
    print(f"  {DIM}Translating to Lean 4...{RESET}")
    theorem_lean = await translate_theorem(client, theorem_nl)
    print(f"  Lean 4: {BOLD}{theorem_lean}{RESET}\n")

    # Initialize shared state
    agents = {}
    for i, strategy in enumerate(STRATEGIES):
        agents[i] = AgentState(
            agent_id=i,
            strategy_name=strategy["name"],
            color=strategy["color"],
        )

    state = SharedState(
        agents=agents,
        theorem_lean=theorem_lean,
        theorem_nl=theorem_nl,
    )

    render_display(state)

    # Launch agents concurrently
    tasks = []
    for i, strategy in enumerate(STRATEGIES):
        task = asyncio.create_task(run_agent(client, i, strategy, state))
        tasks.append(task)

    # Wait for any agent to find a proof or all to exhaust attempts
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

    # If we have a winner, cancel remaining agents
    if state.winner:
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    else:
        await asyncio.gather(*pending, return_exceptions=True)

    render_display(state)

    # Final output
    print()
    if state.winner:
        agent_id, code = state.winner
        a = state.agents[agent_id]
        print(f"{GREEN}{BOLD}═══ PROOF FOUND ═══{RESET}")
        print(f"  Agent {agent_id} ({a.strategy_name}) proved it on attempt {a.attempt}!")
        print(f"  Meetings held: {state.meeting_count}\n")
        print(f"{DIM}{'─' * 60}{RESET}")
        print(code)
        print(f"{DIM}{'─' * 60}{RESET}")

        # Save to library
        name = save_to_library(
            theorem_nl=theorem_nl,
            theorem_lean=theorem_lean,
            proof_code=code,
            agent_strategy=a.strategy_name,
            attempts=a.attempt,
            meetings=state.meeting_count,
        )
        print(f"\n  {GREEN}Saved to library as '{name}'{RESET}")

        return {
            "name": name,
            "nl": theorem_nl,
            "lean": theorem_lean,
            "code": code,
            "strategy": a.strategy_name,
            "attempts": a.attempt,
            "meetings": state.meeting_count,
        }
    else:
        print(f"{RED}{BOLD}═══ NO PROOF FOUND ═══{RESET}")
        print(f"  All agents exhausted their attempts.")
        print(f"  Meetings held: {state.meeting_count}")
        print(f"  Try a simpler theorem or increase MAX_ATTEMPTS.\n")
        return None


async def generate_library(count: int, topic: str | None = None):
    """Iteratively generate and prove theorems, building a library."""
    client = anthropic.AsyncAnthropic()
    init_library()

    print(f"\n{BOLD}{'═' * 60}{RESET}")
    print(f"{BOLD}  LEANBOT — Library Generation Mode{RESET}")
    print(f"{BOLD}{'═' * 60}{RESET}")
    print(f"  Target: {count} theorems")
    if topic:
        print(f"  Topic:  {topic}")
    print()

    proved = 0
    failed = 0
    failed_theorems = []

    for i in range(count):
        print(f"\n{BOLD}{'─' * 60}{RESET}")
        print(
            f"  {BOLD}Theorem {i + 1}/{count}{RESET}  "
            f"(proved: {GREEN}{proved}{RESET}, "
            f"failed: {RED}{failed}{RESET})"
        )
        print(f"{BOLD}{'─' * 60}{RESET}")

        # Generate a theorem idea
        existing = get_library_summary()
        failed_summary = "\n".join(
            f"- {t}" for t in failed_theorems
        )
        print(f"  {DIM}Generating theorem idea...{RESET}")
        ideas = await generate_theorem_ideas(
            client, existing, failed_summary,
            count=1, topic=topic,
        )

        if not ideas:
            print(
                f"  {RED}Failed to generate idea, skipping{RESET}"
            )
            failed += 1
            continue

        theorem_nl = ideas[0]
        print(f"  {BOLD}Idea:{RESET} {theorem_nl}")

        # Try to prove it
        result = await prove_theorem(theorem_nl, client)

        if result:
            proved += 1
        else:
            failed += 1
            failed_theorems.append(theorem_nl)

        # Small delay between theorems to avoid rate limits
        if i < count - 1:
            print(
                f"\n  {DIM}Cooling down before next theorem...{RESET}"
            )
            await asyncio.sleep(3)

    # Final summary
    print(f"\n{BOLD}{'═' * 60}{RESET}")
    print(f"{BOLD}  LIBRARY GENERATION COMPLETE{RESET}")
    print(f"{BOLD}{'═' * 60}{RESET}")
    print(f"  Proved: {GREEN}{proved}{RESET}")
    print(f"  Failed: {RED}{failed}{RESET}")
    print(f"  Success rate: {proved}/{proved + failed} "
          f"({100 * proved // max(1, proved + failed)}%)")
    print()
    print_library_status()

    # Validate the full library compiles
    print(f"  {DIM}Validating library compiles...{RESET}")
    proc = await asyncio.create_subprocess_exec(
        "lean", str(LIBRARY_FILE),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode == 0:
        print(f"  {GREEN}✓ Library compiles successfully!{RESET}\n")
    else:
        err = (stdout.decode() + stderr.decode()).strip()
        print(f"  {RED}✗ Library has compilation errors:{RESET}")
        print(f"  {DIM}{err[:500]}{RESET}\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="Leanbot — Agentic proof generation in Lean 4",
    )
    subparsers = parser.add_subparsers(dest="command")

    # prove: prove a single theorem
    prove_parser = subparsers.add_parser("prove", help="Prove a single theorem")
    prove_parser.add_argument("theorem", nargs="*", help="Theorem in natural language")

    # generate: iteratively generate and prove theorems
    gen_parser = subparsers.add_parser("generate", help="Generate a library of theorems")
    gen_parser.add_argument("count", type=int, help="Number of theorems to generate")
    gen_parser.add_argument("--topic", type=str, default=None,
                            help="Focus on a specific topic (e.g. 'lists', 'arithmetic')")

    # library: show library status
    subparsers.add_parser("library", help="Show the current theorem library")

    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()

    try:
        if args.command == "generate":
            asyncio.run(generate_library(args.count, topic=args.topic))
        elif args.command == "library":
            init_library()
            print_library_status()
        elif args.command == "prove":
            client = anthropic.AsyncAnthropic()
            if args.theorem:
                theorem = " ".join(args.theorem)
            else:
                print(f"{BOLD}LEANBOT{RESET} — Agentic Proof Generation in Lean 4\n")
                theorem = input("State your theorem in natural language: ")
            asyncio.run(prove_theorem(theorem, client))
        else:
            # Default: if bare args given, treat as prove
            if len(sys.argv) > 1:
                theorem = " ".join(sys.argv[1:])
                client = anthropic.AsyncAnthropic()
                asyncio.run(prove_theorem(theorem, client))
            else:
                print(f"{BOLD}LEANBOT{RESET} — Agentic Proof Generation in Lean 4\n")
                print("Usage:")
                print("  python3 leanbot.py prove 'your theorem'")
                print("  python3 leanbot.py generate 10")
                print("  python3 leanbot.py generate 5 --topic 'list operations'")
                print("  python3 leanbot.py library")
    except KeyboardInterrupt:
        print(f"\n{DIM}Interrupted.{RESET}")
