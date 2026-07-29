# 🕵️ Where's That File?

A terminal quiz game. It picks a random file or folder somewhere under a
directory tree on your computer, shows you the name, and asks you to type
where it lives — with Tab-completion, colorized answer grading, a running
score, and a persistent score log across runs.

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

That's it — it'll scan the tree, pick 10 items (medium difficulty, the
default), and start quizzing you one at a time. Type the folder path where
each item lives, relative to the root you gave it, and press **Tab** to
autocomplete. Items sitting directly under the root are never asked about,
since their location would be trivial.

### Difficulty

```bash
python3 file_quiz.py ~/projects -d easy     # 5 questions, favors shallower items
python3 file_quiz.py ~/projects -d medium   # 10 questions, no bias (default)
python3 file_quiz.py ~/projects -d hard     # 10 questions, favors deeply-nested items
```

### Excluding stuff

A sensible default ignore list is built in (`.git`, `node_modules`,
`__pycache__`, `venv`, build/dist dirs, etc.), and dotfiles/dotfolders are
skipped unless you ask for them. You can layer on your own patterns:

```bash
python3 file_quiz.py ~/projects -e "*.log" -e "vendor" -e "tmp/*"
python3 file_quiz.py ~/projects --no-default-excludes   # disable the built-ins
python3 file_quiz.py ~/projects --include-hidden        # allow dotfiles/dotfolders
```

Patterns are shell-glob style (`fnmatch`) and are checked against both the
item's bare name and its path relative to the root — so `node_modules`
matches at any depth, and `build/*` matches paths under any `build/` dir.

You can also drop a `.filequizignore` file (one glob pattern per line, `#`
for comments) at the root of the tree you're quizzing on — it's picked up
automatically, gitignore-style.

### Scoring

Your answer is compared directory-by-directory against the real location,
from the root down. The portion you got right is printed in **green**, the
point where you went off the rails is in **red**. Score = percentage of the
path you nailed before the first mistake; a perfect answer is worth 100
points, a total miss is 0.

Whenever you don't get full marks, you're asked whether to flag that item
"for reorganization" — a lightweight way to build a to-tidy-up list as you
play.

### Score log & history

Every session is appended to `~/.file_quiz/history.jsonl` (override with
`--log-file`). Check your track record for a given root any time:

```bash
python3 file_quiz.py ~/projects --history
```

### Reproducible runs

```bash
python3 file_quiz.py ~/projects --seed 42
```

## All options

```
usage: file_quiz.py [-h] [-d {easy,medium,hard}] [-e PATTERN]
                     [--no-default-excludes] [--include-hidden]
                     [--log-file LOG_FILE] [--seed SEED] [--history]
                     root
```
