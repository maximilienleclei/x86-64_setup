# Local models as coding agents on this repository, December 17-18

Which local setup does this repository's own work best: Pi, sandboxed, on a local Qwen4, unattended.

**Method.** 26 tasks from this repository's history, each a commit with tests: the repository before the
commit, a request written as the user would (naming what the commit's tests need), and the commit's own tests
hidden from the model. A task passes when the hidden tests, `test.py lint` and the Digital Play Interface's
suite pass. 13 tasks are in the Digital Play Interface, 13 elsewhere (backup, git checkouts, Proton, Plasma,
KRdp, the TV screensaver, ...). Each session: `pi -p`, no web tools, 5 GB of RAM, 25 minutes at most; the
real checkout and other runs hidden. Every untouched repository fails its task and every real commit passes.

| Setup | Passed | Median time a task |
| --- | ---: | ---: |
| desktop's Qwen4 (Strata), plain request | 16/26 | 2.5 min |
| desktop's Qwen4, request + how to work here, AGENTS.md loaded | **18/26** | 4 min |
| the same, then a second turn: "review your diff and fix it" | 16/26 (17 before the review) | 6 min |
| the same as the second row, thinking low instead of medium | 11/26 | 4.5 min |
| Legion's Qwen4 (Basalt), plain request | 10/18 (the desktop's, plain: 12 of the same 18) | 3 min |

Read by hand, three failures of the second row are right but for the form the hidden test expects (a spacing,
a one-line array, a loop written differently): about 21/26 do what was asked. What stays wrong is the longer
requests with several precise rules (backup exclusions, git's link fix, the disc index, the TV's report).

- **Tell it how to work here**: AGENTS.md and a few lines (read the code next to the change, update tests and
  docs, run the tests and lint, read the diff) gained two tasks and cost 1.5 minutes each.
- **Thinking low** loses a third of the tasks and saves no time. Keep medium (Qwen4's high).
- **A review turn by the same model** fixed nothing and broke one: not worth it.
- **Legion's Qwen4** did worse than the desktop's on the same tasks; with it loaded, Legion has about 2 GB of RAM
  left, enough for Claude Code to stop its own background jobs.
- Not measured: DeepSeek-V4.1-Flash as the agent (15 tok/s: about 30 minutes a task), AArch64_setup (no tests
  to judge by).

**Use**: the desktop's Qwen4 with AGENTS.md and the working rules in the request, thinking medium, for changes
of one or two rules; check its diff. Longer requests: Claude, or split them.

The tasks, runner and results: `/home/max/app/LLM Serve/dev/bench` (not in the repository).
