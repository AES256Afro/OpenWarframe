"""Take a snapshot from the configured sources."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from ..codex.queries import Codex
from ..config import Settings
from ..fsutil import atomic_write_text
from ..http import CachedClient
from ..sources.account.profile import ProfileError, fetch_profile
from .model import Affiliation, Snapshot
from .parse import _syndicate_name, parse_profile
from .store import SnapshotStore

if TYPE_CHECKING:
    from ..inventory import Inventory

# DE serves the public profile with Cache-Control max-age=600, so what it shows can be that
# much older than the moment it was read.
PROFILE_LAG = timedelta(minutes=10)
# On 2026-12-18 the profile still showed the day before's limits 10.5 minutes after the
# reset; within this window after a reset a profile's daily limits are not trusted to be new.
RESET_DOUBT = timedelta(minutes=30)


def sync_profile(
    settings: Settings, *, force: bool = False, skip_unchanged: bool = True
) -> tuple[Snapshot, Path, bool]:
    """Fetch, parse and store a snapshot.

    Returns ``(snapshot, path, written)``. When the profile payload is identical to the
    latest stored snapshot (the endpoint caches for about 10 minutes) nothing new is
    written and the previous path is returned. Failures come back as ProfileError with a
    message for the player; a profile that downloads but can't be read is kept on disk.
    """
    if not settings.account_id:
        raise ProfileError("no account id configured; run `openwarframe account howto`")
    client = CachedClient(settings.cache_dir)
    try:
        data = fetch_profile(client, settings.account_id, settings.platform, force=force)
    except httpx.HTTPError as exc:
        raise ProfileError(
            f"Could not reach Digital Extremes for your profile ({exc}). Check your internet connection."
        ) from None
    except ValueError as exc:  # the body was not JSON
        raise ProfileError(f"The profile came back in a form OpenWarframe can't read ({exc}).") from None
    finally:
        client.close()
    mark_profile_checked(settings)
    store = SnapshotStore(settings.snapshots_dir)
    if skip_unchanged:  # compare the raw payload first: no need to parse an unchanged profile
        latest_path = store.list()[-1] if store.list() else None
        previous = store.latest()
        if previous is not None and latest_path is not None and previous.raw.get("profile") == data:
            return previous, latest_path, False
    codex = Codex(settings.codex_path) if settings.codex_path.exists() else None
    try:
        snapshot = parse_profile(data, platform=settings.platform, codex=codex)
    except Exception as exc:  # noqa: BLE001 - keep the raw data so nothing is lost
        kept = settings.account_dir / "unreadable-profile.json"
        atomic_write_text(kept, json.dumps(data))
        raise ProfileError(
            f"Your profile downloaded but could not be read ({type(exc).__name__}: {exc}); a game update may "
            f"have changed it. The download is kept at {kept} so it can be read once OpenWarframe is updated."
        ) from None
    finally:
        if codex:
            codex.close()
    return snapshot, store.save(snapshot), True


def mark_profile_checked(settings: Settings) -> None:
    """Remember when the profile was last fetched. An unchanged profile writes no new
    snapshot, so without this a player back from a break would look out of date forever."""
    p = profile_checked_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.touch()


def profile_checked_path(settings: Settings) -> Path:
    return settings.account_dir / "profile-checked"


def reparse(snapshot: Snapshot, codex: Codex | None) -> Snapshot:
    """Re-derive a snapshot from its raw profile with the current codex.

    Names and categories come from the codex, which improves over time; the raw
    payload is the source of truth, so exports always use the latest mapping.
    """
    raw = snapshot.raw.get("profile")
    if not raw:
        return snapshot
    return parse_profile(raw, platform=snapshot.identity.platform, codex=codex, taken_at=snapshot.taken_at)


def daily_standing_cap(mastery_rank: int) -> int:
    """Standing each syndicate can give per day: 16,000 + 500 per Mastery Rank."""
    return 16000 + 500 * max(0, mastery_rank)


def last_reset(now: datetime) -> datetime:
    """The most recent daily reset (00:00 UTC) at or before ``now``."""
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def with_inventory_standing(
    snapshot: Snapshot, inventory: Inventory | None, codex: Codex | None, *, now: datetime | None = None
) -> tuple[Snapshot, dict]:
    """Syndicate ranks, standing and daily limits from the newer of the profile and the inventory.

    The inventory comes straight from DE's servers when it is read; the public profile can
    lag the game (see PROFILE_LAG), so the inventory wins unless the profile was read more
    than that after it. Daily limits read before the last 00:00 UTC reset are full again.
    Returns the snapshot to build from and where those figures came from, for the page.
    """
    now = now or datetime.now(UTC)
    p = snapshot.progression
    inv_at = (inventory.synced_at or inventory.loaded_at) if inventory is not None else None
    use_inv = (
        inventory is not None
        and inventory.affiliations is not None
        and inventory.daily_left is not None
        and inv_at >= snapshot.taken_at - PROFILE_LAG
    )
    if use_inv:
        rows = []
        for a in p.affiliations:
            if a.tag in inventory.affiliations:
                title, standing = inventory.affiliations[a.tag]
                a = a.model_copy(update={"title": title, "standing": standing})
            rows.append(a)
        known = {a.tag for a in p.affiliations}
        rows += [
            Affiliation(tag=tag, name=_syndicate_name(codex, tag), standing=standing, title=title)
            for tag, (title, standing) in inventory.affiliations.items()
            if tag not in known
        ]
        daily, read_at, source = dict(inventory.daily_left), inv_at, "inventory"
    else:
        rows, daily, read_at, source = (
            p.affiliations,
            dict(p.daily_affiliations),
            snapshot.taken_at,
            "profile",
        )
    reset = last_reset(now)
    note = None
    if read_at < reset and daily:
        cap = daily_standing_cap(p.mastery_rank)
        daily = dict.fromkeys(daily, cap)
    elif source == "profile" and read_at < reset + RESET_DOUBT:
        note = (
            "Your profile was read soon after the daily reset, and DE's public profile can take more "
            "than 10 minutes to show the reset. Get inventory from game for the current limits."
        )
    info = {"source": source, "read_at": read_at.isoformat(), "reset": reset.isoformat(), "note": note}
    merged = snapshot.model_copy(
        update={"progression": p.model_copy(update={"affiliations": rows, "daily_affiliations": daily})}
    )
    return merged, info
