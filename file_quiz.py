#!/usr/bin/env python3
"""
file_quiz.py — "Where's That File?"

A terminal quiz game that picks a random file or folder from a directory
tree on your computer and asks you where it lives. Tab-complete your
answer, get a colorized diff against the real path, rack up points,
and flag lost files for reorganization.

Usage:
    python3 file_quiz.py /path/to/root
    python3 file_quiz.py /path/to/root -d hard
    python3 file_quiz.py /path/to/root -e "*.log" -e node_modules --history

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

DEFAULT_EXCLUDE_PATTERNS = [
    ".git", ".hg", ".svn",
    "__pycache__", "*.pyc", "*.pyo",
    ".venv", "venv", "env",
    "node_modules",
    ".idea", ".vscode",
    ".DS_Store", "Thumbs.db",
    ".mypy_cache", ".pytest_cache", ".tox", ".eggs", "*.egg-info",
    ".cache",
    "dist", "build",
]

IGNORE_FILENAME = ".filequizignore"

DIFFICULTIES = {
    "easy":   {"count": 5,  "depth_bias": -1},
    "medium": {"count": 10, "depth_bias": 0},
    "hard":   {"count": 10, "depth_bias": 1},
}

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

HISTORY_DIR = Path.home() / ".file_quiz"
HISTORY_FILE = HISTORY_DIR / "history.jsonl"

GRADES = [
    (95, "S", "🏆 Legendary. You ARE the filesystem."),
    (80, "A", "🌟 Excellent — you clearly know where things live."),
    (65, "B", "👍 Solid. A few stray files, nothing a cleanup won't fix."),
    (45, "C", "🤔 Room to grow. Maybe time for some folder therapy."),
    (0,  "D", "📦 It's giving 'Downloads folder from 2019'."),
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

def load_ignore_file(root: Path) -> list[str]:
    ignore_path = root / IGNORE_FILENAME
    patterns: list[str] = []
    if ignore_path.is_file():
        try:
            for line in ignore_path.read_text(errors="ignore").splitlines():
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


def scan_tree(root: Path, patterns: list[str], include_hidden: bool) -> list[Candidate]:
    """Walk the tree under root, returning candidates whose location is not root itself
    (i.e. at least one directory level below root)."""
    candidates: list[Candidate] = []

    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames.sort()
        cur = Path(dirpath)
        rel_cur = cur.relative_to(root)
        cur_parts = () if rel_cur == Path(".") else rel_cur.parts

        # Prune excluded subdirectories in-place so os.walk doesn't descend into them.
        kept = []
        for d in dirnames:
            rel_posix = "/".join(cur_parts + (d,))
            if is_excluded(d, rel_posix, patterns, include_hidden):
                continue
            kept.append(d)
            if cur_parts:  # depth >= 1 means this dir's location is not root
                candidates.append(Candidate(parts=cur_parts + (d,), is_dir=True))
        dirnames[:] = kept

        if cur_parts:  # only files whose parent isn't root itself
            for f in filenames:
                rel_posix = "/".join(cur_parts + (f,))
                if is_excluded(f, rel_posix, patterns, include_hidden):
                    continue
                candidates.append(Candidate(parts=cur_parts + (f,), is_dir=False))

    return candidates


def weighted_sample(candidates: list[Candidate], depth_bias: int, k: int, rng: random.Random) -> list[Candidate]:
    """Sample k candidates without replacement, biasing towards shallow (-1),
    uniform (0), or deep (+1) answer locations."""
    pool = list(candidates)
    if depth_bias < 0:
        weights = [1.0 / d.location_depth for d in pool]
    elif depth_bias > 0:
        weights = [float(d.location_depth) for d in pool]
    else:
        weights = [1.0 for _ in pool]

    result = []
    for _ in range(min(k, len(pool))):
        total = sum(weights)
        r = rng.uniform(0, total)
        upto = 0.0
        for i, w in enumerate(weights):
            upto += w
            if upto >= r:
                result.append(pool.pop(i))
                weights.pop(i)
                break
    return result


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
# UI
# --------------------------------------------------------------------------

BANNER = r"""
[bold cyan] _       _                     _       ___   ____[/]
[bold cyan]| |     | |                   ( )     / _ \ / __ \[/]
[bold cyan]| |     | |__   ___ _ __ ___  |/  ___| | | | |  | |[/]
[bold cyan]| |     | '_ \ / _ \ '__/ _ \    / __| | | | |  | |[/]
[bold cyan]| |____ | | | |  __/ | |  __/    \__ \ |_| | |__| |[/]
[bold cyan]|______||_| |_|\___|_|  \___|    |___/\___/ \____/[/]
"""


def print_banner(console: Console, root: Path, difficulty: str, num_questions: int) -> None:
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
    console.print(Align.center(info))
    console.print()


def print_question_panel(console: Console, idx: int, total: int, candidate: Candidate) -> None:
    icon = icon_for(candidate)
    kind = "folder" if candidate.is_dir else "file"
    body = Text()
    body.append(f"{icon}  ", style="bold")
    body.append(candidate.name, style="bold white on grey23")
    body.append(f"\n\nWhere does this {kind} live, relative to the root?", style="italic")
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
        prog="file_quiz.py",
        description="A quiz game: guess where a random file or folder lives.",
    )
    p.add_argument("root", help="Root directory to quiz on")
    p.add_argument(
        "-d", "--difficulty", choices=list(DIFFICULTIES), default="medium",
        help="easy=5 questions (shallower items), medium=10 (default), hard=10 (deeper items)",
    )
    p.add_argument(
        "-e", "--exclude", action="append", default=[],
        metavar="PATTERN",
        help="Glob pattern to exclude (name or relative path). Repeatable.",
    )
    p.add_argument(
        "--no-default-excludes", action="store_true",
        help="Disable the built-in exclude list (.git, node_modules, __pycache__, ...)",
    )
    p.add_argument(
        "--include-hidden", action="store_true",
        help="Include dotfiles / dotfolders as candidates",
    )
    p.add_argument(
        "--log-file", type=str, default=str(HISTORY_FILE),
        help=f"Where to keep the score log (default: {HISTORY_FILE})",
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

    if args.history:
        print_history_table(console, read_history(log_path, str(root)), str(root))
        return 0

    if not root.is_dir():
        console.print(f"[bold red]Error:[/] '{root}' is not a directory.")
        return 1

    patterns = [] if args.no_default_excludes else list(DEFAULT_EXCLUDE_PATTERNS)
    patterns += load_ignore_file(root)
    patterns += args.exclude

    diff_cfg = DIFFICULTIES[args.difficulty]
    num_questions = diff_cfg["count"]

    with console.status("[bold cyan]Scanning filesystem...[/]", spinner="dots"):
        candidates = scan_tree(root, patterns, args.include_hidden)

    if not candidates:
        console.print(
            "[bold red]No eligible files or folders found.[/] "
            "(Everything might be excluded, or the tree is too shallow — "
            "remember items directly under root don't count.)"
        )
        return 1

    if len(candidates) < num_questions:
        console.print(
            f"[yellow]Only {len(candidates)} eligible item(s) found; "
            f"asking {len(candidates)} question(s) instead of {num_questions}.[/]"
        )
        num_questions = len(candidates)

    rng = random.Random(args.seed)
    chosen = weighted_sample(candidates, diff_cfg["depth_bias"], num_questions, rng)

    print_banner(console, root, args.difficulty, num_questions)

    results: list[QuestionResult] = []
    try:
        for i, candidate in enumerate(chosen, 1):
            print_question_panel(console, i, num_questions, candidate)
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
        "num_questions": len(results),
        "total_score": sum(r.score for r in results),
        "max_score": len(results) * 100,
        "results": [r.__dict__ for r in results],
    }
    append_history(log_path, record)
    console.print(f"\n[dim]Score saved to {log_path}[/]")

    return 0


if __name__ == "__main__":
    sys.exit(main())
