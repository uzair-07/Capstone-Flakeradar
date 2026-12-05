"""Quarantine: tests that should not fail CI until someone fixes them.

People manage entries in the web app; CI reads `quarantine.json` with its project token.
Quarantined tests keep running and uploading results, so their history stays complete.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.analytics.router import TestSummary, summary_for
from app.analytics.scoring import MIN_RUNS_FOR_SUGGESTION, SUGGEST_THRESHOLD
from app.auth.service import current_user, owned_project
from app.core.errors import ConflictError, NotFoundError
from app.db.session import get_db
from app.models import Project, QuarantineEntry, TestCase, TestCaseStats, User
from app.projects.service import get_project_by_slug, require_project_token

router = APIRouter(tags=["quarantine"])


class QuarantineIn(BaseModel):
    test_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=500)
    source: Literal["manual", "suggestion"] = "manual"


class QuarantineItem(BaseModel):
    entry_id: uuid.UUID
    source: str
    reason: str | None
    quarantined_at: datetime
    test: TestSummary


class QuarantineOverview(BaseModel):
    active: list[QuarantineItem]
    suggestions: list[TestSummary]


class CiQuarantineTest(BaseModel):
    classname: str
    name: str
    file: str | None
    reason: str | None
    since: datetime


class CiQuarantine(BaseModel):
    project: str
    generated_at: datetime
    tests: list[CiQuarantineTest]


def _active_entries(db: Session, project: Project) -> list[tuple[QuarantineEntry, TestCase]]:
    rows = db.execute(
        select(QuarantineEntry, TestCase)
        .join(TestCase, TestCase.id == QuarantineEntry.test_case_id)
        .where(QuarantineEntry.project_id == project.id, QuarantineEntry.removed_at.is_(None))
        .order_by(QuarantineEntry.created_at.desc())
    )
    return [(entry, case) for entry, case in rows]


@router.get(
    "/projects/{project_slug}/quarantine",
    response_model=QuarantineOverview,
    summary="Quarantined tests and suggestions",
)
def overview(
    project_slug: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> QuarantineOverview:
    project = owned_project(db, user, project_slug)
    entries = _active_entries(db, project)
    active = [
        QuarantineItem(
            entry_id=entry.id,
            source=entry.source,
            reason=entry.reason,
            quarantined_at=entry.created_at,
            test=summary_for(case, db.get(TestCaseStats, case.id), entry),
        )
        for entry, case in entries
    ]
    quarantined_ids = {case.id for _, case in entries}
    rows = db.execute(
        select(TestCase, TestCaseStats)
        .join(TestCaseStats, TestCaseStats.test_case_id == TestCase.id)
        .where(
            TestCase.project_id == project.id,
            TestCaseStats.score >= SUGGEST_THRESHOLD,
            TestCaseStats.runs >= MIN_RUNS_FOR_SUGGESTION,
        )
        .order_by(TestCaseStats.score.desc(), TestCase.id)
    )
    suggestions = [
        summary_for(case, stats, None) for case, stats in rows if case.id not in quarantined_ids
    ]
    return QuarantineOverview(active=active, suggestions=suggestions)


@router.post(
    "/projects/{project_slug}/quarantine",
    response_model=QuarantineItem,
    status_code=201,
    summary="Quarantine a test",
)
def add(
    project_slug: str,
    body: QuarantineIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> QuarantineItem:
    project = owned_project(db, user, project_slug)
    case = db.get(TestCase, body.test_id)
    if case is None or case.project_id != project.id:
        raise NotFoundError("No such test in this project.")
    stats = db.get(TestCaseStats, case.id)
    reason = (body.reason or "").strip() or (summary_for(case, stats, None).reason)
    entry = QuarantineEntry(
        project_id=project.id,
        test_case_id=case.id,
        source=body.source,
        reason=reason,
        created_by=user.id,
    )
    db.add(entry)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("This test is already quarantined.") from exc
    return QuarantineItem(
        entry_id=entry.id,
        source=entry.source,
        reason=entry.reason,
        quarantined_at=entry.created_at,
        test=summary_for(case, stats, entry),
    )


@router.delete(
    "/projects/{project_slug}/quarantine/{entry_id}",
    status_code=204,
    summary="Release a test from quarantine",
)
def release(
    project_slug: str,
    entry_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project = owned_project(db, user, project_slug)
    entry = db.get(QuarantineEntry, entry_id)
    if entry is None or entry.project_id != project.id or entry.removed_at is not None:
        raise NotFoundError("No active quarantine entry with this ID.")
    entry.removed_at = datetime.now(UTC)
    db.commit()


@router.get(
    "/projects/{project_slug}/quarantine.json",
    response_model=CiQuarantine,
    summary="Quarantined tests for CI (project token or login)",
)
def for_ci(
    project_slug: str,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> CiQuarantine:
    if authorization:
        project = get_project_by_slug(db, project_slug)
        require_project_token(db, authorization, project)
        db.commit()  # records the token's last use
    else:
        project = owned_project(db, current_user(request, db), project_slug)
    return CiQuarantine(
        project=project.slug,
        generated_at=datetime.now(UTC),
        tests=[
            CiQuarantineTest(
                classname=case.classname,
                name=case.name,
                file=case.file,
                reason=entry.reason,
                since=entry.created_at,
            )
            for entry, case in _active_entries(db, project)
        ],
    )
