"""ORM models. Import every model here so Alembic autogenerate sees it."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from apsui.db import Base


class Job(Base):
    """A worker job (DESIGN.md §2). The files travel through the jobs directory; this is the
    record of it, kept after the files are gone (upload logs, #23, read the details here)."""

    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    """queued, running, ok, error or timeout."""
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The worker's full result: output, error with traceback, and the log tail."""


class Game(Base):
    """A multiworld game. Exactly one is current; the rest are archived (DESIGN.md §3).
    The state only changes through apsui.lifecycle.apply()."""

    __tablename__ = "games"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String(16))
    is_current: Mapped[bool | None] = mapped_column(Boolean, unique=True)
    """True for the current game, NULL once archived: the unique constraint allows only one."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_from: Mapped[str | None] = mapped_column(String(16))
    """The state it was archived in; restore returns it there (Running comes back
    Generated)."""
    archive_size: Mapped[int | None] = mapped_column(BigInteger)
    """Bytes in archives/<id>/, while archived: retention by size adds these up."""


class Upload(Base):
    """One uploaded file and what the checks made of it (DESIGN.md §4). Kept after the
    file is rejected or removed: it is the upload log (#23)."""

    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    kind: Mapped[str] = mapped_column(String(16))
    """yaml (apworld and rom come later)."""
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    """pending, needs-name, accepted, rejected or removed."""
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    """Short and safe to show the uploader; the full detail is in `detail`."""
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The worker's per-document results, or the job's error."""
    name_problems: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    """While needs-name: one entry per document whose slot name must change."""
    worlds: Mapped[dict[str, int] | None] = mapped_column(JSON)
    """The library apworlds it was checked with, {game: apworld id}. Any other game used
    the official built-in world."""
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    """The latest check. A rename checks the file again with a new job."""
    uploaded_by: Mapped[str] = mapped_column(String(64), server_default="admin")
    """`admin`, or `player` from the Player tab (#33)."""
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    uploaded_from: Mapped[str | None] = mapped_column(String(64))
    """A player's client address."""
    receipt_hash: Mapped[str | None] = mapped_column(String(64))
    """SHA-256 of the receipt a player got for it, which lets them see, rename or
    withdraw it (#33)."""
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    slots: Mapped[list[Slot]] = relationship(
        back_populates="upload", cascade="all, delete-orphan", order_by="Slot.document"
    )


class Slot(Base):
    """A player slot from an accepted YAML document."""

    __tablename__ = "slots"
    __table_args__ = (UniqueConstraint("game_id", "name_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id"))
    document: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(16))
    name_key: Mapped[str] = mapped_column(String(64))
    """casefold(name): Archipelago compares names without case."""
    games: Mapped[list[str]] = mapped_column(JSON)
    """Usually one; a weighted `game:` lists every game it could roll."""

    upload: Mapped[Upload] = relationship(back_populates="slots")


class Apworld(Base):
    """An uploaded apworld: waiting for its checks or the admin, in the library, or turned
    down (DESIGN.md §4). Kept after it is rejected: it is the upload log (#23)."""

    __tablename__ = "apworlds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    """checking, pending (waiting for the admin), approved (in the library), rejected, or
    removed (taken out of the library again)."""
    module: Mapped[str | None] = mapped_column(String(255))
    game: Mapped[str | None] = mapped_column(String(255))
    world_version: Mapped[str | None] = mapped_column(String(32))
    minimum_ap_version: Mapped[str | None] = mapped_column(String(32))
    maximum_ap_version: Mapped[str | None] = mapped_column(String(32))
    authors: Mapped[list[str] | None] = mapped_column(JSON)
    manifest: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    files: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    replaces_builtin: Mapped[str | None] = mapped_column(String(32))
    """The built-in world's version, when this apworld's game is built in."""
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    import_result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The worker's import test, or the job's error."""
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    uploaded_by: Mapped[str] = mapped_column(String(64))
    """Only the admin uploads in Alpha 1."""
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    uploaded_from: Mapped[str | None] = mapped_column(String(64))
    """A player's client address."""
    receipt_hash: Mapped[str | None] = mapped_column(String(64))
    """SHA-256 of the receipt a player got for it (#33)."""
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When it was approved or rejected."""


class WorldLock(Base):
    """Which world a game uses in this multiworld: set by the first accepted YAML for it
    (DESIGN.md §4, version locking). Archipelago allows one world per game."""

    __tablename__ = "world_locks"
    __table_args__ = (UniqueConstraint("game_id", "world"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    world: Mapped[str] = mapped_column(String(255))
    """The Archipelago game name, e.g. "Hollow Knight"."""
    apworld_id: Mapped[int | None] = mapped_column(ForeignKey("apworlds.id"))
    """The library apworld, or NULL for the official built-in world."""
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id"))
    """The YAML that set it."""
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    overridden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the admin last changed the version (#34)."""
    rechecked: Mapped[list[int] | None] = mapped_column(JSON)
    """The uploads that override sent back to the worker, by ID."""

    apworld: Mapped[Apworld | None] = relationship()


class Generation(Base):
    """One generation run for a game (DESIGN.md §3, #18): the generation log."""

    __tablename__ = "generations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    status: Mapped[str] = mapped_column(String(16))
    """running, ok or failed."""
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seed_name: Mapped[str | None] = mapped_column(String(64))
    output_file: Mapped[str | None] = mapped_column(String(255))
    """The output zip's name in game/output/."""
    players: Mapped[list[str] | None] = mapped_column(JSON)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    culprits: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    """The uploads AP's error points at: [{"upload_id", "filename", "slots"}]."""


__all__ = [
    "Admin",
    "AdminSession",
    "Apworld",
    "AuditEntry",
    "Base",
    "Game",
    "Generation",
    "Job",
    "Slot",
    "Upload",
    "WorldLock",
]


class Setting(Base):
    """An admin setting, by key (DESIGN.md §2: app.db holds the settings). The settings
    page (#25) is stored under "host"."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)


class Admin(Base):
    """An admin account (DESIGN.md §7, #32). Alpha 2 has one, `admin`, whose password is
    set by whoever opens the admin pages first, or from a shell with `apsui-admin`."""

    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    """scrypt, with its parameters and salt: see apsui.admin_auth."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdminSession(Base):
    """A logged-in admin browser. Only a hash of the cookie's token is stored."""

    __tablename__ = "admin_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditEntry(Base):
    """One admin action (DESIGN.md §7, #37): who, what, when, from where, and how it went."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    actor: Mapped[str | None] = mapped_column(String(64))
    """The admin's username; `shell` for apsui-admin; None for a failed login."""
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str | None] = mapped_column(String(255))
    """What it acted on, e.g. `apworld 3`."""
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Extra facts the action recorded, never a password."""
    status: Mapped[int] = mapped_column(Integer)
    """The HTTP status of the request; 0 for the shell."""
    client: Mapped[str | None] = mapped_column(String(64))
