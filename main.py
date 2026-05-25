"""
CLI Task Manager
---------------------------------------
Commands:
  add / remind / create  → add a task
  list / show / tasks    → show all tasks
  done / complete        → mark a task done
  delete / remove        → delete a task
  overdue                → show overdue tasks
  help                   → show help
  quit / exit            → exit

Example:
  >> remind me to submit coursework tomorrow
  >> add buy groceries by Friday
  >> complete 1
  >> delete 2
"""

import sqlite3
import re
import sys
from datetime import datetime, date, timedelta

# ── Optional: pip install dateparser rich ──────────────────────────────────────
try:
    import dateparser
    HAS_DATEPARSER = True
except ImportError:
    HAS_DATEPARSER = False

try:
    from rich.console import Console
    from rich.table import Table
    from rich import print as rprint
    HAS_RICH = True
    console = Console()
except ImportError:
    HAS_RICH = False
    console = None

# ── Database ───────────────────────────────────────────────────────────────────

DB_PATH = "tasks.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            task      TEXT    NOT NULL,
            due_date  TEXT,
            done      INTEGER DEFAULT 0,
            created   TEXT    DEFAULT (date('now'))
        )
    """)
    conn.commit()
    return conn

# ── Intent Detection ───────────────────────────────────────────────────────────

ADD_WORDS     = {"add", "remind", "create", "schedule", "note", "remember"}
LIST_WORDS    = {"list", "show", "tasks", "all", "what", "display", "view"}
DONE_WORDS    = {"done", "complete", "finish", "finished", "completed", "tick"}
DELETE_WORDS  = {"delete", "remove", "cancel", "drop"}
OVERDUE_WORDS = {"overdue", "late", "missed", "past"}
HELP_WORDS    = {"help", "?", "commands", "how"}
QUIT_WORDS    = {"quit", "exit", "bye", "q"}

def detect_intent(text: str) -> str:
    words = set(text.lower().split())
    if words & QUIT_WORDS:    return "quit"
    if words & HELP_WORDS:    return "help"
    if words & OVERDUE_WORDS: return "overdue"
    if words & DONE_WORDS:    return "done"
    if words & DELETE_WORDS:  return "delete"
    if words & LIST_WORDS:    return "list"
    if words & ADD_WORDS:     return "add"
    # If it looks like a bare number, treat as "done"
    if re.fullmatch(r"\d+", text.strip()):
        return "done"
    return "unknown"

# ── Date Extraction ────────────────────────────────────────────────────────────

# Simple keyword → date offset map (fallback if dateparser not installed)
SIMPLE_DATE_MAP = {
    "today":     0,
    "tonight":   0,
    "tomorrow":  1,
    "yesterday": -1,
    "monday":    None,
    "tuesday":   None,
    "wednesday": None,
    "thursday":  None,
    "friday":    None,
    "saturday":  None,
    "sunday":    None,
}

DAY_NAMES = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"]

def next_weekday(weekday_index: int) -> date:
    """Return the next occurrence of a weekday (0=Mon … 6=Sun)."""
    today = date.today()
    days_ahead = weekday_index - today.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    return today + timedelta(days=days_ahead)

def extract_date_simple(text: str):
    """Fallback date extractor using keyword matching."""
    lower = text.lower()

    # "in N days/weeks"
    m = re.search(r"in\s+(\d+)\s+(day|week)", lower)
    if m:
        n = int(m.group(1))
        if "week" in m.group(2):
            n *= 7
        return date.today() + timedelta(days=n)

    # "next <weekday>"
    m = re.search(r"next\s+(" + "|".join(DAY_NAMES) + r")", lower)
    if m:
        idx = DAY_NAMES.index(m.group(1))
        return next_weekday(idx)

    # bare weekday name
    for i, day in enumerate(DAY_NAMES):
        if re.search(r"\b" + day + r"\b", lower):
            return next_weekday(i)

    # "today" / "tomorrow"
    for keyword, offset in SIMPLE_DATE_MAP.items():
        if offset is not None and re.search(r"\b" + keyword + r"\b", lower):
            return date.today() + timedelta(days=offset)

    # DD/MM/YYYY or YYYY-MM-DD
    m = re.search(r"\b(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?\b", lower)
    if m:
        day_n  = int(m.group(1))
        month_n = int(m.group(2))
        year_n  = int(m.group(3)) if m.group(3) else date.today().year
        if year_n < 100:
            year_n += 2000
        try:
            return date(year_n, month_n, day_n)
        except ValueError:
            pass

    return None  # no date found

def extract_date(text: str):
    if HAS_DATEPARSER:
        result = dateparser.parse(
            text,
            settings={"PREFER_DATES_FROM": "future", "RETURN_AS_TIMEZONE_AWARE": False}
        )
        if result:
            return result.date()
    return extract_date_simple(text)

# ── Task Name Extraction ───────────────────────────────────────────────────────

NOISE_PHRASES = [
    r"remind me to\b", r"remind me\b", r"don't forget to\b", r"remember to\b",
    r"add\b", r"create\b", r"schedule\b", r"note\b",
    r"\bby\b", r"\bdue\b", r"\bon\b", r"\bat\b", r"\bfor\b",
    r"\bnext\b", r"\bthis\b", r"\bcoming\b",
]

DATE_NOISE = (
    r"\b(today|tonight|tomorrow|yesterday|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday|in\s+\d+\s+(day|week)s?|next\s+\w+|"
    r"\d{1,2}[/\-]\d{1,2}([/\-]\d{2,4})?)\b"
)

def extract_task_name(text: str) -> str:
    clean = text
    for phrase in NOISE_PHRASES:
        clean = re.sub(phrase, " ", clean, flags=re.IGNORECASE)
    clean = re.sub(DATE_NOISE, " ", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\s{2,}", " ", clean).strip(" ,.!?")
    return clean if clean else text.strip()

# ── Display Helpers ────────────────────────────────────────────────────────────

def fmt_date(due_date_str):
    if not due_date_str:
        return "no date"
    try:
        d = date.fromisoformat(due_date_str)
        today = date.today()
        delta = (d - today).days
        if delta == 0:   suffix = "  ← TODAY"
        elif delta == 1: suffix = "  ← tomorrow"
        elif delta < 0:  suffix = f"  ⚠ {abs(delta)}d overdue"
        else:            suffix = ""
        return d.strftime("%a %d %b %Y") + suffix
    except ValueError:
        return due_date_str

def status_icon(done: int, due_date_str: str) -> str:
    if done:
        return "✅"
    if due_date_str:
        try:
            d = date.fromisoformat(due_date_str)
            if d < date.today():
                return "❌"  # overdue
        except ValueError:
            pass
    return "⬜"

def print_tasks(rows, title="Your Tasks"):
    if not rows:
        _print("  (no tasks found)")
        return

    if HAS_RICH:
        table = Table(title=title, show_lines=True)
        table.add_column("#",    style="bold cyan",  width=4)
        table.add_column("",    width=3)
        table.add_column("Task", style="white",      min_width=25)
        table.add_column("Due",  style="yellow",     min_width=20)
        for row in rows:
            id_, task, due, done = row
            icon = status_icon(done, due)
            style = "strike dim" if done else ("red" if due and date.fromisoformat(due) < date.today() else "white")
            table.add_row(str(id_), icon, f"[{style}]{task}[/{style}]", fmt_date(due))
        console.print(table)
    else:
        print(f"\n── {title} ──")
        for row in rows:
            id_, task, due, done = row
            icon = status_icon(done, due)
            print(f"  {id_:>3}. {icon} {task:<35} {fmt_date(due)}")
        print()

def _print(msg: str):
    if HAS_RICH:
        rprint(msg)
    else:
        msg = re.sub(r"\[/?[a-z_ ]+\]", "", msg)
        print(msg)

# ── Command Handlers ───────────────────────────────────────────────────────────

def cmd_add(conn, text: str):
    due = extract_date(text)
    task_name = extract_task_name(text)

    if not task_name:
        _print("[red]Couldn't figure out what the task is. Try: 'add buy milk tomorrow'[/red]")
        return

    due_str = due.isoformat() if due else None
    conn.execute("INSERT INTO tasks (task, due_date) VALUES (?, ?)", (task_name, due_str))
    conn.commit()

    date_part = f" due [yellow]{fmt_date(due_str)}[/yellow]" if due_str else " (no due date)"
    _print(f"[green]✓ Added:[/green] [bold]{task_name}[/bold]{date_part}")

def cmd_list(conn, show_done=True):
    rows = conn.execute(
        "SELECT id, task, due_date, done FROM tasks ORDER BY done ASC, due_date ASC NULLS LAST, id ASC"
    ).fetchall()
    if not show_done:
        rows = [r for r in rows if not r[3]]
    print_tasks(rows)

def cmd_done(conn, text: str):
    nums = re.findall(r"\d+", text)
    if not nums:
        _print("[red]Tell me the task number, e.g. 'done 2'[/red]")
        return
    for n in nums:
        row = conn.execute("SELECT task FROM tasks WHERE id=?", (n,)).fetchone()
        if row:
            conn.execute("UPDATE tasks SET done=1 WHERE id=?", (n,))
            _print(f"[green]✓ Completed:[/green] [bold]{row[0]}[/bold]")
        else:
            _print(f"[red]No task with id {n}[/red]")
    conn.commit()

def cmd_delete(conn, text: str):
    nums = re.findall(r"\d+", text)
    if not nums:
        _print("[red]Tell me the task number, e.g. 'delete 3'[/red]")
        return
    for n in nums:
        row = conn.execute("SELECT task FROM tasks WHERE id=?", (n,)).fetchone()
        if row:
            conn.execute("DELETE FROM tasks WHERE id=?", (n,))
            _print(f"[yellow]🗑  Deleted:[/yellow] {row[0]}")
        else:
            _print(f"[red]No task with id {n}[/red]")
    conn.commit()

def cmd_overdue(conn):
    today = date.today().isoformat()
    rows = conn.execute(
        "SELECT id, task, due_date, done FROM tasks WHERE due_date < ? AND done=0 ORDER BY due_date ASC",
        (today,)
    ).fetchall()
    print_tasks(rows, title="Overdue Tasks")

def cmd_help():
    help_text = """
[bold cyan]── CLI Task Manager ──────────────────────────────[/bold cyan]
  [green]add / remind / create[/green]  → add a task
    e.g.  remind me to submit coursework tomorrow
          add call dentist next Friday
          create team meeting in 3 days

  [green]list / show / tasks[/green]    → show all tasks
  [green]overdue[/green]                → show overdue tasks
  [green]done <id>[/green]              → mark task complete
  [green]delete <id>[/green]            → delete a task
  [green]help[/green]                   → show this message
  [green]quit / exit[/green]            → exit
"""
    _print(help_text)

# ── Main Loop ──────────────────────────────────────────────────────────────────

def main():
    conn = init_db()

    if not HAS_DATEPARSER:
        _print("[yellow]Tip: run 'pip install dateparser' for smarter date parsing[/yellow]")
    if not HAS_RICH:
        _print("Tip: run 'pip install rich' for prettier output")

    _print("\n[bold cyan]Task Manager[/bold cyan] — type [green]help[/green] for commands\n")

    while True:
        try:
            user_input = input(">> ").strip()
        except (EOFError, KeyboardInterrupt):
            _print("\n[dim]Bye![/dim]")
            break

        if not user_input:
            continue

        intent = detect_intent(user_input)

        if   intent == "quit":    break
        elif intent == "help":    cmd_help()
        elif intent == "add":     cmd_add(conn, user_input)
        elif intent == "list":    cmd_list(conn)
        elif intent == "done":    cmd_done(conn, user_input)
        elif intent == "delete":  cmd_delete(conn, user_input)
        elif intent == "overdue": cmd_overdue(conn)
        else:
            _print("[dim]Not sure what you mean. Type [green]help[/green] for commands.[/dim]")

    conn.close()

if __name__ == "__main__":
    main()