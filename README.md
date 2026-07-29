# Where's That File?

A terminal quiz game. It picks a random file or folder somewhere under a
directory tree on your computer, shows you the name, and asks you to type
where it lives — with Tab-completion, colorized answer grading, a running
score, a persistent score log, and a plain-text "needs reorganizing" list.

## Install

```bash
pip install -r requirements.txt
```

Needs Python 3.9+. Works on Linux (primary target) and macOS/Windows
(cross-platform via `rich` + `prompt_toolkit`).

## Play

```bash
python3 file_quiz.py /path/to/some/directory
```

That's it — it picks 10 items (medium difficulty, the default) and starts
quizzing you one at a time. Type the folder path where each item lives,
relative to the root you gave it, and press **Tab** to autocomplete. Items
sitting directly under the root are never asked about, since their location
would be trivial.

There's no upfront scan of the whole tree — each question is found by
randomly walking down from the root (list a directory, either stop there or
descend into a random subdirectory, repeat), so it starts instantly and stays
fast even on trees with tens of thousands of directories. It also means a
single huge, flat folder won't dominate the quiz the way it would if every
file were tossed into one big pool and sampled uniformly — each directory
gets a fair shot regardless of how many files it holds. Within a session the
game also avoids repeating the exact same item or (where it can) the same
folder twice.

### Difficulty

Difficulty controls the number of questions and whether you get a hint —
it does **not** change how deep the picked items tend to be (use
`--max-depth` for that):

```bash
python3 file_quiz.py ~/projects -d easy     # 5 questions, shows a depth hint
python3 file_quiz.py ~/projects -d medium   # 10 questions, shows a depth hint (default)
python3 file_quiz.py ~/projects -d hard     # 10 questions, no hint
```

The depth hint tells you how many folders deep the answer is (e.g. "nested 3
folders deep") without telling you which folders — a nudge, not a spoiler.

### Limiting depth

```bash
python3 file_quiz.py ~/projects -m 6      # shorthand
python3 file_quiz.py ~/projects --max-depth 6
```

Caps how many folder levels deep an answer's location can be (the root's
direct children are depth 1). Defaults to **4**. Handy for very deep trees,
or to keep the quiz focused on the upper structure of a project.

### Files only

```bash
python3 file_quiz.py ~/projects -f
python3 file_quiz.py ~/projects --files-only
```

Only asks about files — folders are still walked through to reach them, just
never picked as the answer itself.

### Excluding stuff

A sensible default exclude list ships as a plain text file,
[`default.filequizignore`](default.filequizignore), sitting right next to
the script — it's loaded automatically every run (`.git`, `node_modules`,
`__pycache__`, `venv`, build/dist dirs, and the like). Edit that file any
time to change the defaults for good; no code changes needed. Dotfiles and
dotfolders are skipped by default too, separately from the exclude list.

```bash
python3 file_quiz.py ~/projects -e "*.log" -e "vendor" -e "tmp/*"
python3 file_quiz.py ~/projects --no-default-excludes   # skip default.filequizignore
python3 file_quiz.py ~/projects --include-hidden        # allow dotfiles/dotfolders
```

Patterns are shell-glob style (`fnmatch`) and are checked against both the
item's bare name and its path relative to the root — so `node_modules`
matches at any depth, and `build/*` matches paths under any `build/` dir.

You can also drop a `.filequizignore` file at the root of the tree you're
quizzing on for excludes specific to that project — it's picked up
automatically, gitignore-style, on top of the defaults. See
[`example.filequizignore`](example.filequizignore) for a template you can
copy in and rename.

### Scoring

Your answer is compared directory-by-directory against the real location,
from the root down. The portion you got right is printed in **green**, the
point where you went off the rails is in **red**. Score = percentage of the
path you nailed before the first mistake; a perfect answer is worth 100
points, a total miss is 0.

Whenever you don't get full marks, you're asked whether to flag that item
"for reorganization."

### Score log & history

Every session is appended to `file_quiz_history.jsonl`, kept right next to
the script (override with `--log-file`) — includes the difficulty, max
depth, files-only flag, and a per-question breakdown. Check your track
record for a given root any time:

```bash
python3 file_quiz.py ~/projects --history
```

### Reorganize list

Anything you flag gets appended to `to_reorganize.txt`, also kept next to
the script (override with `--reorg-file`). It's plain text on purpose — one
full path per line with a short comment — so you can open it in any editor,
skim it, delete lines as you tidy things up, or move things around by hand.

### Reproducible runs

```bash
python3 file_quiz.py ~/projects --seed 42
```

## All options

```
usage: file_quiz.py [-h] [-d {easy,medium,hard}] [-e PATTERN] [-m N] [-f]
                     [--no-default-excludes] [--include-hidden]
                     [--log-file LOG_FILE] [--reorg-file REORG_FILE]
                     [--seed SEED] [--history]
                     root
```
