# Optional hardening (user settings)

Nothing here is required. The lab works with the project files in `.factory/` alone, and
`python -m qlab verify` detects tampering even with no hooks at all. These steps only add
defence in depth on your own machine. Review each one before applying it.

## 1. Check the project hook is active

In the Factory app open a session in this folder, run `/hooks` and look under **Project** for the
`PreToolUse` entry from `.factory/hooks.json`. Factory asks you to trust the folder first; hooks do
not run in untrusted folders.

The hook command is relative (`.factory/hooks/guard.py`), so it works when the session's working
directory is the repository root (the default when you open the folder). It tries `python3`, then
`python`, then `py -3`, so it runs on Windows (cmd.exe), macOS and Linux.

## 2. Keep autonomy modest for lab sessions

Lower autonomy means more confirmations before shell commands. Medium or lower is a good default
for research sessions. See the Factory docs on autonomy levels.

## 3. Optional permission rules

If you want an extra layer beyond the hook, add deny rules for edits under `sealed/`, `ledger/`
and `results/` in your **user** settings following the Factory permission-rules documentation.
Do not commit personal settings to this repository.

## 4. Git-level protection

* Protect the default branch and require the CI workflow (`.github/workflows/ci.yml`) to pass.
  It runs the test suite and `python -m qlab verify` on every push.
* Optionally sign commits so the ledger history is attributable.

## 5. What hardening cannot do

A determined user with shell access can always rewrite files. The design goal is that such
rewriting is **detectable** (hash chain, seal hashes, result hashes) rather than impossible.
