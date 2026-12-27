"""Projects: a shared context, and optionally a git repository, for tasks and chats."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Connection, Project, User, new_id
from ..runtime.projects import check_repo_url, repo_for
from ..workspaces import WorkspaceError, valid_ref
from .deps import ApiError, CurrentUser, Svc, owned
from .schemas import In, Name, Ok, Out

router = APIRouter(prefix="/api/projects", tags=["Projects"])


class ProjectIn(In):
    name: Name
    description: str = Field(default="", max_length=4000)
    repo_url: str = Field(default="", max_length=1000)
    default_branch: str = Field(default="", max_length=200)
    connection_id: str | None = None
    test_command: str = Field(default="", max_length=500)


class ProjectOut(Out):
    id: str
    name: str
    description: str
    repo_url: str
    default_branch: str
    connection_id: str | None
    test_command: str
    created_at: datetime


class SyncOut(Out):
    default_branch: str


async def _check(session: AsyncSession, user: User, body: ProjectIn) -> None:
    if body.repo_url:
        try:
            await check_repo_url(body.repo_url, admin=user.role == "admin")
        except WorkspaceError as exc:
            raise ApiError(422, str(exc), errors={"repo_url": str(exc)}) from exc
    if body.default_branch and not valid_ref(body.default_branch):
        raise ApiError(
            422, "That is not a valid branch name", errors={"default_branch": "Not valid"}
        )
    if body.connection_id:
        connection = await owned(session, Connection, body.connection_id, user, "This account")
        if connection.provider not in ("github", "gitlab"):
            raise ApiError(422, "Choose a GitHub or GitLab account")


@router.get("")
async def list_projects(user: CurrentUser, services: Svc) -> list[ProjectOut]:
    async with services.db.read() as session:
        rows = await session.scalars(
            select(Project).where(Project.user_id == user.id).order_by(Project.name)
        )
        return [ProjectOut.model_validate(row) for row in rows]


@router.post("", status_code=201)
async def create_project(body: ProjectIn, user: CurrentUser, services: Svc) -> ProjectOut:
    async with services.tx() as tx:
        await _check(tx.session, user, body)
        row = Project(id=new_id(), user_id=user.id, **body.model_dump())
        tx.session.add(row)
        await tx.session.flush()
        tx.record(user.id, "project.created", f"Added the project {row.name}", actor="user")
    return ProjectOut.model_validate(row)


@router.put("/{project_id}")
async def update_project(
    project_id: str, body: ProjectIn, user: CurrentUser, services: Svc
) -> ProjectOut:
    async with services.tx() as tx:
        row = await owned(tx.session, Project, project_id, user, "This project")
        await _check(tx.session, user, body)
        moved = row.repo_url != body.repo_url
        for key, value in body.model_dump().items():
            setattr(row, key, value)
    if moved:
        services.workspaces.remove_repo(project_id)
    return ProjectOut.model_validate(row)


@router.delete("/{project_id}")
async def delete_project(project_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Delete a project, its notes and the local copy of its repository. The remote is not touched."""
    async with services.tx() as tx:
        row = await owned(tx.session, Project, project_id, user, "This project")
        await tx.session.delete(row)
        tx.record(user.id, "project.deleted", f"Deleted the project {row.name}", actor="user")
    services.workspaces.remove_repo(project_id)
    services.memory.delete_owner("projects", project_id)
    return Ok()


@router.post("/{project_id}/test")
async def test_project(project_id: str, user: CurrentUser, services: Svc) -> SyncOut:
    """Fetch the repository to check the address and access."""
    async with services.db.read() as session:
        row = await owned(session, Project, project_id, user, "This project")
        try:
            repo = await repo_for(services, session, row)
            if repo is None:
                raise ApiError(409, "This project has no repository")
            branch = await services.workspaces.sync(repo)
        except WorkspaceError as exc:
            raise ApiError(409, str(exc)) from exc
    return SyncOut(default_branch=branch)
