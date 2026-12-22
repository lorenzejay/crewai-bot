"""Identity + memory, in plain files.

Three layers:
- Storage: markdown under ``memory/``.
- Always loaded: SOUL.md, IDENTITY.md, USER.md and MEMORY.md are appended to
  the agent's backstory at every start.
- Searched when needed: ``memory/daily/YYYY-MM-DD.md`` notes, written with the
  ``memory_note`` tool and found with ``memory_search`` (keyword scoring).
- Built on top: a nightly "dream" folds recent daily notes into MEMORY.md.

Swap ``search()`` for a vector index when keyword recall stops being enough.
"""

from __future__ import annotations

import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from bot.core.config import MEMORY_DIR, STATE_DIR

ALWAYS_LOADED = ["SOUL.md", "IDENTITY.md", "USER.md", "MEMORY.md"]
DAILY_DIR = MEMORY_DIR / "daily"
HISTORY_DIR = MEMORY_DIR / ".history"
_LAST_DREAM = STATE_DIR / "last_dream"
_MAX_MEMORY_CHARS = 12_000


def load_identity() -> str:
    """The text appended to the agent's backstory at startup."""
    parts = []
    for name in ALWAYS_LOADED:
        path = MEMORY_DIR / name
        if not path.exists():
            continue
        text = path.read_text().strip()
        if name == "MEMORY.md" and len(text) > _MAX_MEMORY_CHARS:
            text = "…(older memory truncated)\n" + text[-_MAX_MEMORY_CHARS:]
        parts.append(f"<{name}>\n{text}\n</{name}>")
    return "\n\n".join(parts)


def recent_activity(outbox: Path, *, entries: int = 8, chars: int = 600) -> str:
    """What the bot told the user lately, for a fresh conversation to start from.

    Each conversation lasts a day at most (see ``Session`` in ``__main__``), so a
    new one would otherwise not know what it already reported.
    """
    if not outbox.exists():
        return ""
    blocks = [b.strip() for b in outbox.read_text().split("\n## ") if b.strip()]
    recent = blocks[-entries:]
    return "\n\n".join(
        "## " + (b if len(b) <= chars else b[:chars] + " …") for b in recent
    ).replace("## ## ", "## ")


def heartbeat_checklist() -> str:
    path = MEMORY_DIR / "HEARTBEAT.md"
    return path.read_text().strip() if path.exists() else ""


def append_note(text: str, tags: list[str] | None = None) -> Path:
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    path = DAILY_DIR / f"{date.today().isoformat()}.md"
    tag_str = f" [{', '.join(tags)}]" if tags else ""
    line = f"- {time.strftime('%H:%M')}{tag_str} {text.strip()}\n"
    with path.open("a") as fh:
        fh.write(line)
    return path


def search(query: str, limit: int = 8) -> list[dict[str, Any]]:
    terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]
    if not terms:
        return []
    files = sorted(DAILY_DIR.glob("*.md"), reverse=True) if DAILY_DIR.exists() else []
    files.append(MEMORY_DIR / "MEMORY.md")
    hits = []
    for recency, path in enumerate(files):
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            low = line.lower()
            score = sum(low.count(t) for t in terms)
            if score:
                # Prefer more matching terms, then more recent files.
                hits.append((score - recency * 0.01, path.stem, line.strip()))
    hits.sort(key=lambda h: h[0], reverse=True)
    return [{"source": src, "text": text} for _, src, text in hits[:limit]]


# --- dream ------------------------------------------------------------------

DREAM_PROMPT = """You maintain MEMORY.md, the long-term memory of a personal bot.
Fold the new daily notes into it. Rules:
- Keep durable facts, preferences, decisions, open loops, and project context.
- Drop chatter, one-off tool output and anything resolved and no longer useful.
- Merge duplicates; newer information wins over older.
- Keep it under ~300 lines, organized under clear markdown headings.
- Return ONLY the full new MEMORY.md content, then this line by itself:
{end}

<current MEMORY.md>
{memory}
</current MEMORY.md>

<new daily notes>
{notes}
</new daily notes>
"""


# Proof the model finished: a reply cut off at the output limit would otherwise
# replace MEMORY.md with its first half.
_DREAM_END = "<!-- end of memory -->"


def last_dream_date() -> date | None:
    try:
        return date.fromisoformat(_LAST_DREAM.read_text().strip())
    except (OSError, ValueError):
        return None


def dream(llm: Any, days: int = 7) -> str:
    """Fold daily notes since the last dream into MEMORY.md. Returns a summary."""
    since = last_dream_date() or date.today() - timedelta(days=days)
    notes = []
    for path in sorted(DAILY_DIR.glob("*.md")) if DAILY_DIR.exists() else []:
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day >= since:
            notes.append(f"### {path.stem}\n{path.read_text().strip()}")
    if not notes:
        _LAST_DREAM.write_text(date.today().isoformat())
        return "No new notes to fold."

    memory_path = MEMORY_DIR / "MEMORY.md"
    current = memory_path.read_text() if memory_path.exists() else ""
    new = llm.call(
        [
            {
                "role": "user",
                "content": DREAM_PROMPT.format(
                    memory=current, notes="\n\n".join(notes), end=_DREAM_END
                ),
            }
        ]
    )
    new = str(new).strip()
    if not new:
        return "Dream produced nothing; MEMORY.md unchanged."
    new, finished, _ = new.partition(_DREAM_END)
    new = new.strip()
    if not finished or not new:
        raise RuntimeError("the new MEMORY.md came back incomplete; kept the old one")

    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    if current:
        (HISTORY_DIR / f"MEMORY-{time.strftime('%Y%m%d-%H%M%S')}.md").write_text(
            current
        )
    memory_path.write_text(new + "\n")
    _LAST_DREAM.write_text(date.today().isoformat())
    return f"Folded {len(notes)} day(s) of notes into MEMORY.md."
