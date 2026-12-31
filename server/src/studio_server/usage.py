"""Overview of how a person uses Studio ("Your Studio in numbers"), for that person alone.

`GET /api/usage?period=weeks4|weeks12|year|all` counts when it is asked and only from what is already
there: the saved chats, the gallery and the list of videos. Nothing is measured, stored or sent for it. What it read of a
chat stays in memory until Studio quits or the overview is switched off (`usage_overview` in the
settings), so that the next look does not read every file again; that memory holds times, word counts
and names of models, no text.

What counts:
- A question is a message of the person, an answer one of the model, both as the chat shows them now.
  Earlier versions of an answer do not count. A message that a branch of a chat took along counts once.
- Messages from an import (ChatGPT, Claude …) do not count: they were not written here.
- Temporary chats never count. They are not on the disk, and nothing about them is remembered.
- Of the videos every finished one in the list counts: clips, films and the ones that were kept there.
- Deleted chats, images and videos are gone from here as well.
"""

from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from . import i18n
from .chats import ID_RE, display_title
from .i18n import msg

PERIODS = {"weeks4": 4, "weeks12": 12, "year": 52, "all": None}
#: "All" with more weeks than this is shown by month.
MAX_WEEKS = 60
TOP = 5
LONGEST = 5
MAX_MODELS = 8

i18n.register({
    "usage.off": {
        "en": "The overview is switched off. Settings, Help and overview, switches it on again.",
        "de": "Die Übersicht ist ausgeschaltet. Unter Einstellungen, Hilfe und Übersicht, schaltest du sie wieder ein.",
    },
})


@dataclass
class _Chat:
    id: str
    created: str
    title: str
    own_title: bool
    persona: str | None
    project: str | None
    #: (id of the message, local time, words, skill used by hand)
    asked: list[tuple[str, datetime, int, str | None]] = field(default_factory=list)
    #: (id, local time, words, model, tokens per second, seconds of thinking, seconds in all, skills)
    answered: list[tuple[str, datetime, int, str | None, float | None, float, float, tuple[str, ...]]] = field(default_factory=list)


def _time(value: Any) -> datetime | None:
    """A stored time in the time of this computer."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return at.astimezone().replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def _number(value: Any) -> float:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e9  # NaN fails both
    return float(value) if ok else 0.0


def _name(skill: Any) -> str | None:
    name = skill.get("name") if isinstance(skill, dict) else None
    return name if isinstance(name, str) and name else None


def read_chat(chat: dict[str, Any]) -> _Chat:
    persona, project = chat.get("persona_id"), chat.get("projekt_id")
    out = _Chat(chat["id"], str(chat.get("created_at") or ""), str(chat.get("title") or ""), not chat.get("auto_title", True),
                persona if isinstance(persona, str) else None, project if isinstance(project, str) else None)
    imported = chat.get("imported")
    before = _time(imported.get("at")) if isinstance(imported, dict) else None
    for m in chat.get("messages") or []:
        at = _time(m.get("created_at"))
        if at is None or before is not None and at <= before or m.get("partial"):
            continue
        words = len((m.get("content") or "").split())
        key = str(m.get("id") or f"{out.id}:{len(out.asked)}:{len(out.answered)}")
        if m["role"] == "user":
            out.asked.append((key, at, words, _name(m.get("skill"))))
        elif m["role"] == "assistant":
            stats = m.get("stats") if isinstance(m.get("stats"), dict) else {}
            model = stats.get("model")
            found = m.get("skills") if isinstance(m.get("skills"), list) else []
            out.answered.append((key, at, words, model if isinstance(model, str) and model else None,
                                 _number(stats.get("tokens_per_second")) or None, _number(stats.get("thinking_seconds")),
                                 _number(stats.get("seconds")), tuple(filter(None, map(_name, found)))))
    return out


def _week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _next_month(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


class Usage:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self._seen: dict[str, tuple[tuple[int, int, int], _Chat]] = {}

    def forget(self) -> None:
        self._seen = {}

    def _chats(self) -> list[_Chat]:
        store = self.studio.chats
        seen: dict[str, tuple[tuple[int, int, int], _Chat]] = {}
        for path in store.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue
            try:
                st = path.stat()
            except OSError:
                continue  # deleted a moment ago
            state = (st.st_ino, st.st_size, st.st_mtime_ns)
            known = self._seen.get(path.name)
            if known is None or known[0] != state:
                chat = store._read(path)
                if chat is None:
                    continue  # damaged: the self-check and Operations say so
                known = (state, read_chat(chat))
            seen[path.name] = known
        self._seen = seen
        return sorted((chat for _, chat in seen.values()), key=lambda c: c.created)

    def view(self, period: str, now: datetime | None = None) -> dict[str, Any]:
        today = (now or datetime.now()).date()
        weeks = PERIODS[period]
        since = _week(today) - timedelta(weeks=weeks - 1) if weeks else None

        def inside(at: datetime) -> bool:
            return (since is None or at.date() >= since) and at.date() <= today

        counted: set[str] = set()
        asked: list[tuple[datetime, int]] = []
        answered: list[tuple[datetime, int]] = []
        speeds: dict[str, list[float]] = {}
        models: Counter[str] = Counter()
        thought: Counter[str] = Counter()
        unknown = writing = 0
        skills: Counter[str] = Counter()
        personas: Counter[str] = Counter()
        projects: Counter[str] = Counter()
        chats: list[tuple[int, int, _Chat]] = []
        used: list[tuple[str, datetime]] = []
        for chat in self._chats():
            questions = words = messages = 0
            for key, at, count, skill in chat.asked:
                if key in counted or not inside(at):
                    continue
                counted.add(key)
                asked.append((at, count))
                questions += 1
                words += count
                if skill:
                    skills[skill] += 1
            messages = questions
            for key, at, count, model, speed, thinking, seconds, found in chat.answered:
                if key in counted or not inside(at):
                    continue
                counted.add(key)
                answered.append((at, count))
                messages += 1
                words += count
                writing += seconds
                skills.update(set(found))
                if model is None:
                    unknown += 1
                    continue
                models[model] += 1
                thought[model] += round(thinking, 1)
                if speed:
                    speeds.setdefault(model, []).append(speed)
            if not messages:
                continue
            chats.append((messages, words, chat))
            used += [(chat.id, at) for _, at, *_ in chat.asked if inside(at)]
            if chat.persona:
                personas[chat.persona] += questions
            if chat.project:
                projects[chat.project] += questions

        images = [at for meta in self.studio.images.all() if (at := _time(meta.get("created_at"))) and inside(at)]
        videos = [at for row in list(self.studio.videos.rows.values()) if row["state"] == "done" and not row.get("deleted_at")
                  and (at := _time(row.get("created_at"))) and inside(at)]
        first = min((at.date() for at in [*(a for a, _ in asked), *(a for a, _ in answered), *images, *videos]), default=None)
        unit, spans = self._spans(since or first or today, today)
        questions_in, answers_in, images_in, videos_in = (self._sort(times, unit) for times in
                                                          ([a for a, _ in asked], [a for a, _ in answered], images, videos))
        chats_in = Counter(day for _, day in {(key, day) for key, at in used for day in self._sort([at], unit)})
        hours = Counter(at.hour for at, _ in asked)
        days = Counter(at.weekday() for at, _ in asked)
        longest = sorted(chats, key=lambda c: (-c[0], -c[1]))[:LONGEST]
        return {
            "enabled": True,
            "period": period,
            "from": (since or first or today).isoformat(),
            "to": today.isoformat(),
            "totals": {
                "chats": len(chats), "questions": len(asked), "answers": len(answered), "images": len(images), "videos": len(videos),
                "words_asked": sum(n for _, n in asked), "words_answered": sum(n for _, n in answered),
                "answer_seconds": round(writing), "thinking_seconds": round(sum(thought.values())),
            },
            "unit": unit,
            "spans": [{"start": day.isoformat(), "chats": chats_in[day], "questions": questions_in[day], "answers": answers_in[day],
                       "images": images_in[day], "videos": videos_in[day]} for day in spans],
            "hours": [hours[h] for h in range(24)],
            "weekdays": [days[d] for d in range(7)],
            "models": [{"name": name, "answers": count, "thinking_seconds": round(thought[name]),
                        "tokens_per_second": round(statistics.median(speeds[name]), 1) if speeds.get(name) else None}
                       for name, count in models.most_common(MAX_MODELS)],
            "models_unknown": unknown,
            "skills": [{"name": name, "count": count} for name, count in skills.most_common(TOP)],
            "personas": self._named(personas, self.studio.context.personas.list()),
            "projects": self._named(projects, self.studio.projekte.store.list()),
            "longest": [{"id": chat.id, "title": chat.title if chat.own_title else display_title(chat.title),
                         "messages": messages, "words": words} for messages, words, chat in longest],
        }

    @staticmethod
    def _spans(first: date, last: date) -> tuple[Literal["week", "month"], list[date]]:
        start = _week(first)
        weeks = (last - start).days // 7 + 1
        if weeks <= MAX_WEEKS:
            return "week", [start + timedelta(weeks=n) for n in range(weeks)]
        months = [first.replace(day=1)]
        while (following := _next_month(months[-1])) <= last:
            months.append(following)
        return "month", months

    @staticmethod
    def _sort(times: list[datetime], unit: str) -> Counter[date]:
        return Counter(_week(at.date()) if unit == "week" else at.date().replace(day=1) for at in times)

    @staticmethod
    def _named(counts: Counter[str], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """With the names of today; what the person has deleted since has none and is left out."""
        names = {item["id"]: item["name"] for item in items}
        return [{"name": names[key], "count": count} for key, count in counts.most_common() if key in names and count][:TOP]


def register(app: Any, studio: Any) -> None:
    usage = Usage(studio)
    studio.usage_overview = usage  # studio.usage() is the disk space

    @app.get("/api/usage")
    async def get_usage(period: Literal["weeks4", "weeks12", "year", "all"] = "weeks12"):
        if not studio.einstellungen.get("usage_overview"):
            usage.forget()
            raise HTTPException(409, msg("usage.off"))
        return await run_in_threadpool(usage.view, period)
