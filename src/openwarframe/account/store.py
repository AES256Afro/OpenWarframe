"""Snapshot store (the newest 30 plus one a week are kept) and diffs between snapshots."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..fsutil import atomic_write_text
from .model import Snapshot

log = logging.getLogger(__name__)

KEEP_RECENT = 30  # every snapshot this new is kept; older ones thin out to one per week


class SnapshotStore:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, snapshot: Snapshot) -> Path:
        stamp = snapshot.taken_at.strftime("%Y-%m-%dT%H%M%SZ")
        path = self.directory / f"{stamp}.json"
        atomic_write_text(path, snapshot.model_dump_json(indent=1))
        self.prune()
        return path

    def prune(self, *, keep_recent: int = KEEP_RECENT) -> int:
        """Delete old snapshots, keeping the newest ``keep_recent`` and the newest of every
        older ISO week, so the history stays useful without growing forever. Returns how many
        were removed; files whose names are not snapshot stamps are left alone."""
        dated = []
        for p in self.list():
            try:
                dated.append((p, datetime.strptime(p.stem, "%Y-%m-%dT%H%M%SZ")))
            except ValueError:
                continue
        older = dated[:-keep_recent] if keep_recent else dated
        weeks_kept: set[tuple[int, int]] = set()
        removed = 0
        for p, when in reversed(older):  # newest first, so the newest of each week stays
            week = when.isocalendar()[:2]
            if week not in weeks_kept:
                weeks_kept.add(week)
                continue
            try:
                p.unlink()
                removed += 1
            except OSError as exc:
                log.warning("could not remove old snapshot %s: %s", p.name, exc)
        return removed

    def list(self) -> list[Path]:
        return sorted(self.directory.glob("*.json"))

    def load(self, ref: str | Path) -> Snapshot:
        if ref in ("latest", "previous"):
            # skip damaged files, so one bad snapshot never locks the player out
            want, seen = (0 if ref == "latest" else 1), 0
            for path in reversed(self.list()):
                try:
                    snap = self._read(path)
                except (ValueError, OSError) as exc:  # pydantic's ValidationError is a ValueError
                    log.warning("skipping unreadable snapshot %s: %s", path.name, exc)
                    continue
                if seen == want:
                    return snap
                seen += 1
            raise FileNotFoundError(f"no readable {ref} snapshot in {self.directory}")
        return self._read(self._resolve(ref))

    @staticmethod
    def _read(path: Path) -> Snapshot:
        return Snapshot.model_validate_json(path.read_text(encoding="utf-8"))

    def latest(self) -> Snapshot | None:
        try:
            return self.load("latest")
        except FileNotFoundError:
            return None

    def _resolve(self, ref: str | Path) -> Path:
        candidates = self.list()
        # keywords first: a stray file called "latest" in the current folder must not win
        if ref == "latest" and candidates:
            return candidates[-1]
        if ref == "previous" and len(candidates) >= 2:
            return candidates[-2]
        p = Path(ref)
        if p.suffix.lower() == ".json" and p.is_file():
            return p
        for c in candidates:
            if c.stem.startswith(str(ref)):
                return c
        raise FileNotFoundError(f"no snapshot matching {ref!r} in {self.directory}")


@dataclass
class SnapshotDiff:
    before: datetime
    after: datetime
    mastery_rank: tuple[int, int]
    play_time_h: float
    missions_completed: int
    newly_mastered: list[str] = field(default_factory=list)
    newly_leveled: list[str] = field(default_factory=list)  # first XP ever
    rank_ups: list[tuple[str, int, int]] = field(default_factory=list)
    new_nodes: list[str] = field(default_factory=list)
    new_steel_path_nodes: list[str] = field(default_factory=list)
    standing: list[tuple[str, int]] = field(default_factory=list)
    challenges_progressed: list[tuple[str, int, int]] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not any(
            [
                self.mastery_rank[0] != self.mastery_rank[1],
                self.newly_mastered,
                self.newly_leveled,
                self.rank_ups,
                self.new_nodes,
                self.new_steel_path_nodes,
                self.standing,
                self.challenges_progressed,
            ]
        )


def diff_snapshots(a: Snapshot, b: Snapshot) -> SnapshotDiff:
    """What changed from snapshot ``a`` (older) to ``b`` (newer)."""
    ia = {i.item: i for i in a.progression.items}
    ib = {i.item: i for i in b.progression.items}
    d = SnapshotDiff(
        before=a.taken_at,
        after=b.taken_at,
        mastery_rank=(a.progression.mastery_rank, b.progression.mastery_rank),
        play_time_h=((b.progression.play_time_s or 0) - (a.progression.play_time_s or 0)) / 3600,
        missions_completed=(b.progression.missions_completed or 0) - (a.progression.missions_completed or 0),
    )
    for key, it in ib.items():
        old = ia.get(key)
        if old is None:
            d.newly_leveled.append(it.name)
            if it.mastered:
                d.newly_mastered.append(it.name)
            continue
        if it.mastered and not old.mastered:
            d.newly_mastered.append(it.name)
        elif it.rank > old.rank:
            d.rank_ups.append((it.name, old.rank, it.rank))

    na = {n.node: n for n in a.progression.nodes}
    for n in b.progression.nodes:
        old = na.get(n.node)
        label = f"{n.name} ({n.planet})"
        if old is None:
            d.new_nodes.append(label)
            if n.steel_path:
                d.new_steel_path_nodes.append(label)
        elif n.steel_path and not old.steel_path:
            d.new_steel_path_nodes.append(label)

    sa = {x.tag: x.standing for x in a.progression.affiliations}
    for x in b.progression.affiliations:
        delta = x.standing - sa.get(x.tag, 0)
        if delta:
            d.standing.append((x.name, delta))

    ca = {c.name: c.progress for c in a.progression.challenges}
    for c in b.progression.challenges:
        old = ca.get(c.name, 0)
        if c.progress > old:
            d.challenges_progressed.append((c.name, old, c.progress))
    return d
