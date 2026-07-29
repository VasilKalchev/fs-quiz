#!/usr/bin/env python3
"""
fs-quiz — "Where's That File?"

A terminal quiz game that picks a random file or folder from a directory
tree on your computer and asks you where it lives. Tab-complete your
answer, get a colorized diff against the real path, rack up points,
and flag lost files for reorganization.

Usage:
    python3 fs_quiz.py /path/to/root
    python3 fs_quiz.py /path/to/root -d hard -m 6
    python3 fs_quiz.py /path/to/root -f -e "*.log" -e node_modules --history

See README.md for the full rundown.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.align import Align
from rich import box
from rich.rule import Rule

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import PathCompleter
    from prompt_toolkit.styles import Style as PTStyle
    _HAS_PROMPT_TOOLKIT = True
except ImportError:  # pragma: no cover
    _HAS_PROMPT_TOOLKIT = False


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent

# Built-in default excludes live in an editable file next to the script, so
# they can be tweaked without touching code. This is a minimal safety-net in
# case that file is ever missing (e.g. only fs_quiz.py got copied).
FALLBACK_EXCLUDE_PATTERNS = [".git", "__pycache__", "node_modules", ".venv", "venv"]

DEFAULT_EXCLUDES_FILE = SCRIPT_DIR / "default.fsquizignore"
USER_EXCLUDES_FILE = SCRIPT_DIR / "user.fsquizignore"   # personal, machine-specific excludes
IGNORE_FILENAME = ".fsquizignore"                        # per-project override, read from the quiz root

HISTORY_FILE = SCRIPT_DIR / "fs_quiz_history.jsonl"
REORG_FILE = SCRIPT_DIR / "fs_quiz_reorganize.txt"

DEFAULT_MAX_DEPTH = 4

# Chance, at each level while descending, that the random walk stops and picks
# something from the *current* directory instead of going deeper. Fixed —
# depth is controlled by --max-depth, not by difficulty.
STOP_PROB = 0.5

DIFFICULTIES = {
    "easy":   {"count": 5,  "show_depth": True},
    "medium": {"count": 10, "show_depth": True},
    "hard":   {"count": 10, "show_depth": False},
}

MAX_PICK_ATTEMPTS = 60

FILE_ICONS = {
    ".py": "🐍", ".js": "📜", ".ts": "📜", ".java": "☕", ".c": "⚙️", ".cpp": "⚙️",
    ".jpg": "🖼️", ".jpeg": "🖼️", ".png": "🖼️", ".gif": "🖼️", ".svg": "🖼️",
    ".mp3": "🎵", ".wav": "🎵", ".flac": "🎵",
    ".mp4": "🎬", ".mov": "🎬", ".mkv": "🎬",
    ".txt": "📝", ".md": "📝",
    ".pdf": "📕", ".doc": "📘", ".docx": "📘",
    ".xls": "📗", ".xlsx": "📗", ".csv": "📊",
    ".zip": "🗜️", ".tar": "🗜️", ".gz": "🗜️", ".rar": "🗜️",
    ".json": "🧾", ".yaml": "🧾", ".yml": "🧾", ".xml": "🧾",
    ".sh": "🐚", ".exe": "🧩",
}
FOLDER_ICON = "📁"
DEFAULT_FILE_ICON = "📄"

GRADES = [
    (95, "S", "🏆 Legendary. You ARE the filesystem."),
    (80, "A", "🌟 Excellent — you clearly know where things live."),
    (65, "B", "👍 Solid. A few stray files, nothing a cleanup won't fix."),
    (45, "C", "🤔 Room to grow. Maybe time for some folder therapy."),
    (0,  "D", "🌀 Certified chaos — even `find` gave up looking."),
]


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

@dataclass
class Candidate:
    parts: tuple           # full path parts relative to root, including the item itself
    is_dir: bool

    @property
    def name(self) -> str:
        return self.parts[-1]

    @property
    def location_parts(self) -> tuple:
        """The parent directory path relative to root — this is the answer."""
        return self.parts[:-1]

    @property
    def location_depth(self) -> int:
        return len(self.location_parts)


@dataclass
class QuestionResult:
    name: str
    is_dir: bool
    correct: str
    guess: str
    score: int
    flagged: bool = False


# --------------------------------------------------------------------------
# Scanning
# --------------------------------------------------------------------------

def load_patterns_file(path: Path) -> list[str]:
    """Read a gitignore-style file: one glob pattern per line, '#' comments,
    blank lines ignored. Returns [] if the file doesn't exist."""
    patterns: list[str] = []
    if path.is_file():
        try:
            for line in path.read_text(errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    patterns.append(line)
        except OSError:
            pass
    return patterns


def is_excluded(name: str, rel_posix: str, patterns: list[str], include_hidden: bool) -> bool:
    if not include_hidden and name.startswith(".") and name not in (".",):
        return True
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
            return True
    return False


def _list_children(path: Path, parts: tuple, patterns: list[str], include_hidden: bool) -> tuple[list[str], list[str]]:
    """One shallow directory listing — the only filesystem work each step of the
    random walk does. Never recurses, never touches siblings' subtrees."""
    dirs: list[str] = []
    files: list[str] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                name = entry.name
                rel_posix = "/".join(parts + (name,))
                if is_excluded(name, rel_posix, patterns, include_hidden):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        dirs.append(name)
                    elif entry.is_file(follow_symlinks=False):
                        files.append(name)
                except OSError:
                    continue
    except (PermissionError, FileNotFoundError, NotADirectoryError):
        pass
    return dirs, files


def random_walk_pick(
    root: Path, patterns: list[str], include_hidden: bool,
    stop_prob: float, max_depth: Optional[int], files_only: bool, rng: random.Random,
) -> Optional[Candidate]:
    """Pick one item without ever touching the whole tree: starting at root,
    repeatedly list just the current directory and either stop (picking one of
    its entries) or descend into a uniformly-random subdirectory. This keeps
    big flat directories from dominating the pool the way a full-tree, every-
    file-is-equal sample would, and costs only a handful of directory listings
    per question — not a walk of the entire tree.

    Root's own children are never selectable (depth must be >= 1). Returns
    None on a structural dead end (nothing left to pick or descend into)."""
    parts: tuple = ()
    current = root
    depth = 0

    while True:
        dirs, files = _list_children(current, parts, patterns, include_hidden)
        selectable = files if files_only else (dirs + files)
        can_select_here = depth >= 1 and bool(selectable)
        can_descend = bool(dirs) and (max_depth is None or depth < max_depth)

        if not can_select_here and not can_descend:
            return None

        if can_select_here and can_descend:
            stop = rng.random() < stop_prob
        else:
            stop = can_select_here

        if stop:
            name = rng.choice(selectable)
            return Candidate(parts=parts + (name,), is_dir=name in dirs)

        name = rng.choice(dirs)
        current = current / name
        parts = parts + (name,)
        depth += 1


def pick_candidate(
    root: Path, patterns: list[str], include_hidden: bool,
    stop_prob: float, max_depth: Optional[int], files_only: bool, rng: random.Random,
    used_items: set, avoid_locations: set,
) -> Optional[Candidate]:
    """Retry the random walk a bounded number of times to dodge exact repeats
    and, where possible, items whose location was already asked about this
    session — without ever falling back to a full scan."""
    fallback: Optional[Candidate] = None
    for _ in range(MAX_PICK_ATTEMPTS):
        cand = random_walk_pick(root, patterns, include_hidden, stop_prob, max_depth, files_only, rng)
        if cand is None:
            continue
        if cand.parts in used_items:
            continue
        if fallback is None:
            fallback = cand
        if cand.location_parts not in avoid_locations:
            return cand
    return fallback


# --------------------------------------------------------------------------
# Matching / scoring
# --------------------------------------------------------------------------

def normalize_guess(raw: str) -> tuple:
    raw = raw.strip().replace("\\", "/")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    return tuple(parts)


def render_comparison(actual_parts: tuple, guess_parts: tuple) -> tuple[Text, int]:
    matched = 0
    for a, g in zip(actual_parts, guess_parts):
        if a.lower() == g.lower():
            matched += 1
        else:
            break

    text = Text()
    for i, part in enumerate(actual_parts):
        if i > 0:
            text.append("/", style="dim")
        style = "bold green" if i < matched else "bold red"
        text.append(part, style=style)
    return text, matched


def score_for(matched: int, total: int) -> int:
    if total == 0:
        return 0
    return round(100 * matched / total)


def icon_for(candidate: Candidate) -> str:
    if candidate.is_dir:
        return FOLDER_ICON
    ext = Path(candidate.name).suffix.lower()
    return FILE_ICONS.get(ext, DEFAULT_FILE_ICON)


# --------------------------------------------------------------------------
# History log
# --------------------------------------------------------------------------

def append_history(log_path: Path, record: dict) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def read_history(log_path: Path, root: Optional[str] = None) -> list[dict]:
    if not log_path.is_file():
        return []
    records = []
    with log_path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if root is None or rec.get("root") == root:
                records.append(rec)
    return records


# --------------------------------------------------------------------------
# Reorganize list — plain text, meant to be opened and edited by hand
# --------------------------------------------------------------------------

def append_reorg_entries(reorg_path: Path, root: Path, results: list["QuestionResult"]) -> int:
    flagged = [r for r in results if r.flagged]
    if not flagged:
        return 0

    is_new = not reorg_path.is_file()
    reorg_path.parent.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")

    with reorg_path.open("a", encoding="utf-8") as f:
        if is_new:
            f.write("# fs-quiz — items flagged for reorganization\n")
            f.write("# One item per line (full path). Edit or delete lines freely\n")
            f.write("# as you tidy things up — this file is just plain text.\n\n")
        for r in flagged:
            full_path = root / r.correct / r.name if r.correct else root / r.name
            f.write(f"{full_path}  # flagged {today}, guessed \"{r.guess or '(nothing)'}\"\n")

    return len(flagged)


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------

BANNER = r"""
[bold yellow]              ┌─────────────────────┐[/]
[bold yellow]              │ [dim]▭▭▭▭▭▭▭▭▭▭▭▭▭[/] │[/]
[bold yellow]              ├─────────────────────┤[/]
[bold yellow]              │ [dim]▭▭▭▭▭▭▭▭▭▭▭▭▭[/] │[/]
[bold yellow]              ├─────────────────────┤[/]
[bold yellow]              │ [dim]▭▭▭▭▭▭▭▭▭▭▭▭▭[/] │  🔍[/]
[bold yellow]              └─────────────────────┘[/]
"""


def print_banner(console: Console, root: Path, difficulty: str, num_questions: int,
                  max_depth: Optional[int], files_only: bool) -> None:
    console.print(Align.center(Text.from_markup(BANNER)))
    console.print(
        Align.center(
            Text("W H E R E ' S   T H A T   F I L E ? 🕵️", style="bold white on dark_magenta")
        )
    )
    console.print()
    info = Table.grid(padding=(0, 2))
    info.add_row("[bold]Root:[/]", f"[cyan]{root}[/]")
    info.add_row("[bold]Difficulty:[/]", f"[yellow]{difficulty}[/]")
    info.add_row("[bold]Questions:[/]", f"[yellow]{num_questions}[/]")
    info.add_row("[bold]Max depth:[/]", f"[yellow]{max_depth if max_depth is not None else 'unlimited'}[/]")
    if files_only:
        info.add_row("[bold]Mode:[/]", "[yellow]files only[/]")
    console.print(Align.center(info))
    console.print()


def print_question_panel(console: Console, idx: int, total: int, candidate: Candidate, show_depth: bool) -> None:
    icon = icon_for(candidate)

    body = Text()
    body.append("Where is that file/folder?", style="italic")
    body.append("\n\n")

    if show_depth:
        for _ in range(candidate.location_depth):
            body.append("?", style="bold dim")
            body.append("/", style="dim")
    body.append(f"{icon} ", style="bold")
    body.append(candidate.name, style="bold white on grey23")

    panel = Panel(
        Align.center(body),
        title=f"[bold cyan]Question {idx}/{total}[/]",
        border_style="magenta",
        box=box.ROUNDED,
        padding=(1, 4),
    )
    console.print(panel)


def prompt_for_path(root: Path) -> str:
    if _HAS_PROMPT_TOOLKIT:
        completer = PathCompleter(only_directories=True, get_paths=lambda: [str(root)])
        style = PTStyle.from_dict({"": "fg:#00ffaa"})
        session = PromptSession(completer=completer, style=style)
        return session.prompt("📂 your answer (Tab to autocomplete) > ")
    else:  # pragma: no cover - fallback if prompt_toolkit missing
        return input("📂 your answer > ")


def print_result_panel(console: Console, result: QuestionResult, comparison: Text) -> None:
    if result.score == 100:
        header = "[bold green]✅ Nailed it![/]"
        border = "green"
    elif result.score > 0:
        header = "[bold yellow]🤏 Close-ish![/]"
        border = "yellow"
    else:
        header = "[bold red]❌ Nope![/]"
        border = "red"

    body = Table.grid(padding=(0, 1))
    body.add_row("[bold]You said:[/]", result.guess or "[dim](nothing)[/]")
    body.add_row("[bold]Actual location:[/]", comparison)
    body.add_row("[bold]Points:[/]", f"[bold]{result.score}[/] / 100")

    console.print(Panel(body, title=header, border_style=border, box=box.ROUNDED))


def ask_yes_no(question: str) -> bool:
    while True:
        ans = input(f"{question} [y/N] > ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("", "n", "no"):
            return False


def print_final_summary(console: Console, results: list[QuestionResult], difficulty: str) -> None:
    total_score = sum(r.score for r in results)
    max_score = len(results) * 100
    pct = (total_score / max_score * 100) if max_score else 0

    grade, tagline = "D", ""
    for threshold, g, tag in GRADES:
        if pct >= threshold:
            grade, tagline = g, tag
            break

    console.print()
    console.print(Rule("[bold magenta]FINAL SCORE[/]", style="magenta"))

    table = Table(show_header=True, header_style="bold cyan", box=box.SIMPLE_HEAVY)
    table.add_column("#", justify="right")
    table.add_column("Item")
    table.add_column("Score", justify="right")
    table.add_column("Flagged")
    for i, r in enumerate(results, 1):
        icon = FOLDER_ICON if r.is_dir else DEFAULT_FILE_ICON
        score_style = "green" if r.score == 100 else ("yellow" if r.score > 0 else "red")
        table.add_row(
            str(i),
            f"{icon} {r.name}",
            f"[{score_style}]{r.score}[/]",
            "🚩" if r.flagged else "",
        )
    console.print(table)

    summary = Table.grid(padding=(0, 2))
    summary.add_row("[bold]Total:[/]", f"[bold]{total_score}[/] / {max_score}  ({pct:.0f}%)")
    summary.add_row("[bold]Grade:[/]", f"[bold gold3]{grade}[/]")
    summary.add_row("[bold]Difficulty:[/]", difficulty)
    console.print(Panel(Align.center(summary), border_style="bold magenta", box=box.DOUBLE))
    console.print(Align.center(Text(tagline, style="italic")))

    flagged = [r for r in results if r.flagged]
    if flagged:
        console.print()
        console.print("[bold]🚩 Marked for reorganization:[/]")
        for r in flagged:
            console.print(f"  • {r.name}  [dim]({r.correct})[/]")


def print_history_table(console: Console, records: list[dict], root: str) -> None:
    if not records:
        console.print(f"[dim]No history yet for {root}.[/]")
        return
    table = Table(title=f"History for {root}", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("When")
    table.add_column("Difficulty")
    table.add_column("Score")
    table.add_column("%")
    for rec in records[-20:]:
        pct = rec["total_score"] / rec["max_score"] * 100 if rec.get("max_score") else 0
        table.add_row(
            rec.get("timestamp", "?")[:19].replace("T", " "),
            rec.get("difficulty", "?"),
            f"{rec.get('total_score')}/{rec.get('max_score')}",
            f"{pct:.0f}%",
        )
    console.print(table)
    best = max(records, key=lambda r: r["total_score"] / r["max_score"] if r.get("max_score") else 0)
    best_pct = best["total_score"] / best["max_score"] * 100 if best.get("max_score") else 0
    console.print(f"[bold]Best run:[/] {best['total_score']}/{best['max_score']} ({best_pct:.0f}%) on {best.get('timestamp','?')[:19]}")


# --------------------------------------------------------------------------
# Main game
# --------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fs_quiz.py",
        description="A quiz game: guess where a random file or folder lives.",
    )
    p.add_argument("root", help="Root directory to quiz on")
    p.add_argument(
        "-d", "--difficulty", choices=list(DIFFICULTIES), default="medium",
        help="easy=5 questions, medium=10 (default) — both show a depth hint; "
             "hard=10, no depth hint",
    )
    p.add_argument(
        "-e", "--exclude", action="append", default=[],
        metavar="PATTERN",
        help="Glob pattern to exclude (name or relative path). Repeatable.",
    )
    p.add_argument(
        "-m", "--max-depth", type=int, default=DEFAULT_MAX_DEPTH, metavar="N",
        help="Cap how many folder levels deep an answer's location can be "
             f"(root's direct children are depth 1). Default: {DEFAULT_MAX_DEPTH}.",
    )
    p.add_argument(
        "-f", "--files-only", action="store_true",
        help="Only ask about files, never folders",
    )
    p.add_argument(
        "--no-default-excludes", action="store_true",
        help=f"Skip {DEFAULT_EXCLUDES_FILE.name} and {USER_EXCLUDES_FILE.name} (both next to the script)",
    )
    p.add_argument(
        "--include-hidden", action="store_true",
        help="Include dotfiles / dotfolders as candidates",
    )
    p.add_argument(
        "--log-file", type=str, default=str(HISTORY_FILE),
        help=f"Where to keep the score log (default: {HISTORY_FILE.name}, next to the script)",
    )
    p.add_argument(
        "--reorg-file", type=str, default=str(REORG_FILE),
        help=f"Where to keep the reorganize list (default: {REORG_FILE.name}, next to the script)",
    )
    p.add_argument("--seed", type=int, default=None, help="Random seed, for reproducible quizzes")
    p.add_argument(
        "--history", action="store_true",
        help="Show past scores for this root and exit (no quiz played)",
    )
    return p


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    console = Console()

    root = Path(args.root).expanduser().resolve()
    log_path = Path(args.log_file).expanduser()
    reorg_path = Path(args.reorg_file).expanduser()

    if args.history:
        print_history_table(console, read_history(log_path, str(root)), str(root))
        return 0

    if not root.is_dir():
        console.print(f"[bold red]Error:[/] '{root}' is not a directory.")
        return 1

    if args.max_depth is not None and args.max_depth < 1:
        console.print("[bold red]Error:[/] --max-depth must be at least 1.")
        return 1

    patterns: list[str] = []
    if not args.no_default_excludes:
        file_defaults = load_patterns_file(DEFAULT_EXCLUDES_FILE)
        patterns += file_defaults if file_defaults else FALLBACK_EXCLUDE_PATTERNS
        patterns += load_patterns_file(USER_EXCLUDES_FILE)
    patterns += load_patterns_file(root / IGNORE_FILENAME)
    patterns += args.exclude

    diff_cfg = DIFFICULTIES[args.difficulty]
    num_questions = diff_cfg["count"]
    show_depth = diff_cfg["show_depth"]

    rng = random.Random(args.seed)
    print_banner(console, root, args.difficulty, num_questions, args.max_depth, args.files_only)

    results: list[QuestionResult] = []
    used_items: set = set()
    avoid_locations: set = set()
    try:
        for i in range(1, num_questions + 1):
            candidate = pick_candidate(
                root, patterns, args.include_hidden, STOP_PROB, args.max_depth, args.files_only,
                rng, used_items, avoid_locations,
            )
            if candidate is None:
                if i == 1:
                    console.print(
                        "[bold red]No eligible files or folders found.[/] "
                        "(Everything might be excluded, the tree may be too shallow — "
                        "items directly under root don't count — or --max-depth is too low.)"
                    )
                    return 1
                console.print("[yellow]Ran out of new items to ask about — wrapping up early.[/]")
                break

            used_items.add(candidate.parts)
            avoid_locations.add(candidate.location_parts)

            print_question_panel(console, i, num_questions, candidate, show_depth)
            raw_guess = prompt_for_path(root)
            guess_parts = normalize_guess(raw_guess)
            actual_parts = candidate.location_parts

            comparison, matched = render_comparison(actual_parts, guess_parts)
            score = score_for(matched, len(actual_parts))

            result = QuestionResult(
                name=candidate.name,
                is_dir=candidate.is_dir,
                correct="/".join(actual_parts),
                guess="/".join(guess_parts),
                score=score,
            )

            print_result_panel(console, result, comparison)

            if score < 100:
                result.flagged = ask_yes_no("🗂️  Mark this item for reorganization?")

            results.append(result)
            console.print()
    except (KeyboardInterrupt, EOFError):
        console.print("\n[yellow]Quiz cut short — tallying what we've got...[/]")

    if not results:
        console.print("[dim]No questions answered. See you next time![/]")
        return 0

    print_final_summary(console, results, args.difficulty)

    record = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "root": str(root),
        "difficulty": args.difficulty,
        "max_depth": args.max_depth,
        "files_only": args.files_only,
        "num_questions": len(results),
        "total_score": sum(r.score for r in results),
        "max_score": len(results) * 100,
        "results": [r.__dict__ for r in results],
    }
    append_history(log_path, record)
    console.print(f"[dim]Score saved to {log_path}[/]")

    flagged_count = append_reorg_entries(reorg_path, root, results)
    if flagged_count:
        console.print(f"[dim]{flagged_count} item(s) added to {reorg_path}[/]")

    return 0


if __name__ == "__main__":
    sys.exit(main())
