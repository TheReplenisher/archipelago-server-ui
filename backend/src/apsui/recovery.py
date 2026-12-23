"""Settles what a stopped web service left half-done, when it starts again.

An upload's check, an apworld's import test and a generation all end when their worker job
is collected. If the service stopped before the job was queued, or the job queue was lost,
that never happens: the upload would stay "checking" and keep the game from being locked,
or the game would stay Generating, with no way out from the page. Jobs that are still
queued, running or waiting to be collected are left alone.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from apsui import apworlds, generation, uploads
from apsui.config import Settings
from apsui.jobs import JobQueue
from apsui.lifecycle import Action, GameState, apply
from apsui.models import Apworld, Game, Generation, Job, Upload

log = logging.getLogger(__name__)

CODE = "interrupted"
AGAIN = "Interrupted by a restart; upload it again"


def recover(session: Session, jobs: JobQueue, settings: Settings) -> None:
    live = jobs.live_ids()
    settled = []
    for upload in session.scalars(select(Upload).where(Upload.status == "pending")):
        if upload.job_id not in live:
            uploads.interrupt(settings, upload, CODE, AGAIN)
            settled.append(f"upload {upload.id}")
    for apworld in session.scalars(select(Apworld).where(Apworld.status == "checking")):
        if apworld.job_id not in live:
            apworlds.interrupt(settings, apworld, CODE, AGAIN)
            settled.append(f"apworld {apworld.id}")
    for job in session.scalars(select(Job).where(Job.status.in_(("queued", "running")))):
        if job.id not in live:
            job.status, job.finished_at = "error", datetime.now(UTC)
            job.error_code, job.error_message = CODE, "The job was lost in a restart"
    session.commit()

    for run in list(session.scalars(select(Generation).where(Generation.status == "running"))):
        if run.job_id not in live:
            game = session.get_one(Game, run.game_id)
            generation.fail(session, game, run, CODE, "Interrupted by a restart; generate again")
            settled.append(f"generation {run.id}")

    # A Generating game with no run under way: from a version that recorded the two apart.
    stuck = select(Game).where(Game.state == GameState.GENERATING)
    for game in list(session.scalars(stuck)):
        runs = select(Generation).where(Generation.game_id == game.id)
        latest = session.scalars(runs.order_by(Generation.id.desc())).first()
        if latest is not None and latest.status == "running":
            continue
        output = latest.output_file if latest is not None and latest.status == "ok" else None
        made = output is not None and (generation.output_dir(settings) / output).is_file()
        apply(session, game, Action.GENERATION_SUCCEEDED if made else Action.GENERATION_FAILED)
        settled.append(f"game {game.id}")
    if settled:
        log.warning("Settled after a restart: %s", ", ".join(settled))
