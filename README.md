# fs-quiz - "Where's That File?"

A terminal quiz game that checks whether you've actually organized your
files in a way you can navigate, not just in a way that looked tidy at the
time. It picks a random file or folder somewhere under a directory tree on
your computer, shows you the name, and asks you to type where it lives. If
you can't find your own files without help, that's a sign your folder
structure isn't as intuitive as you think.

## Install

Since this is hosted on GitHub, grab a copy first:

```bash
git clone https://github.com/<your-username>/fs-quiz.git
cd fs-quiz
```

(Or download the repo as a ZIP from GitHub and extract it.)

Then install the dependencies:

```bash
pip install -r requirements.txt
```

Needs Python 3.9+. Works on Linux (primary target) and macOS/Windows.

## Play

```bash
python3 fs-quiz.py /path/to/some/directory
```

That's it: it picks 10 items (medium difficulty, the default) and starts
quizzing you one at a time. Type the folder path where each item lives,
relative to the root you gave it. Items sitting directly under the root
are never asked about, since their location would be trivial.

Each question is found by randomly walking down from the root: list a
directory, either stop there or descend into a random subdirectory, repeat.
This keeps things fast even on very large trees, and gives every directory
a fair chance of being picked from, regardless of how many files it
contains. Within a session the game also avoids repeating the exact same
item or, where possible, the same folder twice.

### The hint

The question asks "Where is that file?" or "Where is that folder?" and
shows the root directory followed by the item's path, with the folders in
between replaced by question marks:

```
Where is that file?

/home/username/my_files/?/?/?/filename.ext
```

On easy and medium, the number of `?` matches how many folders deep the
item actually is. On hard, there's no `?` at all: just the root and the
item.

### Difficulty

Difficulty controls the number of questions and whether you get that hint.
It does not change how deep the picked items tend to be; use `--max-depth`
for that.

```bash
python3 fs-quiz.py ~/projects -d easy     # 5 questions, shows the hint
python3 fs-quiz.py ~/projects -d medium   # 10 questions, shows the hint (default)
python3 fs-quiz.py ~/projects -d hard     # 10 questions, no hint
```

### Limiting depth

```bash
python3 fs-quiz.py ~/projects -m 6      # shorthand
python3 fs-quiz.py ~/projects --max-depth 6
```

Caps how many folder levels deep an answer's location can be (the root's
direct children are depth 1). Defaults to **4**. Handy for very deep trees,
or to keep the quiz focused on the upper structure of the file system.

### Files only

```bash
python3 fs-quiz.py ~/projects -f
python3 fs-quiz.py ~/projects --files-only
```

Only asks about files; folders are still walked through to reach them,
just never picked as the answer itself.

### Excluding stuff

Two plain text files sit next to the script and are both loaded
automatically every run, on top of each other:

- **[`default.fsquizignore`](default.fsquizignore)**: the project's
  built-in list (`.git`, `node_modules`, `__pycache__`, `venv`, build/dist
  dirs, and the like). Edit it to change the defaults for good.
- **[`user.fsquizignore`](user.fsquizignore)**: empty out of the box; put
  your own personal, machine-specific excludes here (e.g. `Downloads`,
  `Screenshots`) so they apply no matter which project you quiz on,
  without touching the project's own defaults file.

Dotfiles and dotfolders are skipped by default too, separately from both
files.

```bash
python3 fs-quiz.py ~/projects -e "*.log" -e "vendor" -e "tmp/*"
python3 fs-quiz.py ~/projects --no-default-excludes   # skip both of the files above
python3 fs-quiz.py ~/projects --include-hidden        # allow dotfiles/dotfolders
```

Patterns are shell-glob style (`fnmatch`) and are checked against both the
item's bare name and its path relative to the root, so `node_modules`
matches at any depth, and `build/*` matches paths under any `build/` dir.

You can also drop a `.fsquizignore` file at the root of the tree you're
quizzing on for excludes specific to that project. It's picked up
automatically, gitignore-style, on top of the two files above. See
[`example.fsquizignore`](example.fsquizignore) for a template you can copy
in and rename.

### Scoring

Your answer is compared directory by directory against the real location,
from the root down. The portion you got right is printed in **green**, the
point where you went off the rails is in **red**. Score = percentage of the
path you nailed before the first mistake; a perfect answer is worth 100
points, a total miss is 0.

Whenever you don't get full marks, you're asked whether to flag that item
"for reorganization."

### Score log & history

Every session is appended to `fs-quiz-history.jsonl`, kept right next to
the script (override with `--log-file`). It includes the difficulty, max
depth, files-only flag, and a per-question breakdown. Check your track
record for a given root any time:

```bash
python3 fs-quiz.py ~/projects --history
```

### Reorganize list

Anything you flag gets appended to `fs-quiz-reorganize.txt`, also kept
next to the script (override with `--reorg-file`). It's plain text on
purpose: one full path per line with a short comment, so you can open it
in any editor, skim it, delete lines as you tidy things up, or move things
around by hand.

### Reproducible runs

```bash
python3 fs-quiz.py ~/projects --seed 42
```

## All options

```
usage: fs-quiz.py [-h] [-d {easy,medium,hard}] [-e PATTERN] [-m N] [-f]
                   [--no-default-excludes] [--include-hidden]
                   [--log-file LOG_FILE] [--reorg-file REORG_FILE]
                   [--seed SEED] [--history]
                   root
```
