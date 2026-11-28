from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, update

from .database import Agent, Evaluation, ScheduledRun, Team, now
from .collaboration import create_isolated_run, evaluation_data, run_config, snapshot_fingerprint, team_data, team_snapshot
from .runtime import execute_run


class SpecialistInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(max_length=36)
    role: str = Field(min_length=1,max_length=200,pattern=r"\S")


class TeamInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1,max_length=80,pattern=r"\S")
    supervisor_id: str = Field(max_length=36)
    specialists: list[SpecialistInput] = Field(min_length=1,max_length=3)
    version: int | None = Field(default=None,ge=1)

    @model_validator(mode="after")
    def distinct(self):
        ids = [item.agent_id for item in self.specialists]
        if len(ids) != len(set(ids)) or self.supervisor_id in ids:
            raise ValueError("Choose distinct specialists and a separate supervisor")
        return self


class EvaluationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_id: str
    prompt: str = Field(min_length=1,max_length=1500,pattern=r"\S")
    required_terms: list[str] = Field(min_length=1,max_length=10)

    @model_validator(mode="after")
    def terms(self):
        self.required_terms = list(dict.fromkeys(term.strip() for term in self.required_terms))
        if any(not term or len(term)>100 for term in self.required_terms):
            raise ValueError("Use 1–10 nonblank terms of at most 100 characters")
        return self


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_id: str
    prompt: str = Field(min_length=1,max_length=1500,pattern=r"\S")
    due_at: datetime

    @model_validator(mode="after")
    def future(self):
        if self.due_at.tzinfo is None:
            raise ValueError("Schedule time must include a UTC offset")
        self.due_at = self.due_at.astimezone(timezone.utc).replace(tzinfo=None)
        if not now() < self.due_at <= now()+timedelta(days=30):
            raise ValueError("Schedule within the next 30 days")
        return self


def schedule_data(row):
    return {k:getattr(row,k) for k in ("id","team_id","team_version","prompt","due_at","status","run_id","error","created_at")}


def collaboration_router(db_session, workspace, current_user, owned):
    router = APIRouter(prefix="/api/v1",tags=["collaboration"])
    db_dep, wid_dep, user_dep = Depends(db_session,scope="function"), Depends(workspace), Depends(current_user)

    def validate_team(db,body,wid):
        owned(db,Agent,body.supervisor_id,wid)
        for item in body.specialists:
            owned(db,Agent,item.agent_id,wid)

    @router.get("/teams")
    def teams(wid=wid_dep,db=db_dep):
        return [team_data(row) for row in db.scalars(select(Team).where(Team.workspace_id==wid).order_by(Team.created_at))]

    @router.post("/teams",status_code=201)
    def create_team(body:TeamInput,wid=wid_dep,db=db_dep):
        validate_team(db,body,wid)
        if db.scalar(select(func.count()).select_from(Team).where(Team.workspace_id==wid))>=20:
            raise HTTPException(409,"Team limit reached (20)")
        row = Team(workspace_id=wid,name=body.name.strip(),supervisor_id=body.supervisor_id,specialists=[item.model_dump() for item in body.specialists])
        db.add(row); db.commit()
        return team_data(row)

    @router.put("/teams/{team_id}")
    def edit_team(team_id:str,body:TeamInput,wid=wid_dep,db=db_dep):
        row = owned(db,Team,team_id,wid); validate_team(db,body,wid)
        if body.version is None:
            raise HTTPException(422,"Include the current team version")
        changed = db.execute(update(Team).where(Team.id==team_id,Team.version==body.version).values(name=body.name.strip(),supervisor_id=body.supervisor_id,specialists=[item.model_dump() for item in body.specialists],version=Team.version+1))
        if not changed.rowcount:
            db.rollback(); raise HTTPException(409,"Team changed. Refresh before saving.")
        db.commit(); db.refresh(row)
        return team_data(row)

    @router.get("/evaluations")
    def evaluations(wid=wid_dep,db=db_dep):
        return [evaluation_data(db,row) for row in db.scalars(select(Evaluation).where(Evaluation.workspace_id==wid).order_by(Evaluation.created_at.desc()).limit(30))]

    @router.get("/evaluations/{evaluation_id}")
    def evaluation(evaluation_id:str,wid=wid_dep,db=db_dep):
        return evaluation_data(db,owned(db,Evaluation,evaluation_id,wid))

    @router.post("/evaluations",status_code=202)
    def compare(body:EvaluationInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        team = owned(db,Team,body.team_id,wid)
        config = {**run_config(db,owned(db,Agent,team.supervisor_id,wid)),"agent_id":team.supervisor_id}
        baseline = create_isolated_run(db,wid,user.id,body.prompt,config)
        together = create_isolated_run(db,wid,user.id,body.prompt,{**config,"team":team_snapshot(db,team)})
        row = Evaluation(workspace_id=wid,team_id=team.id,baseline_run_id=baseline.id,team_run_id=together.id,prompt=body.prompt,required_terms=body.required_terms)
        db.add(row); db.commit()
        for run in (baseline,together):
            request.app.state.executor.submit(execute_run,request.app,run.id)
        return evaluation_data(db,row)

    @router.get("/schedules")
    def schedules(wid=wid_dep,db=db_dep):
        return [schedule_data(row) for row in db.scalars(select(ScheduledRun).where(ScheduledRun.workspace_id==wid).order_by(ScheduledRun.created_at.desc()).limit(100))]

    @router.post("/schedules",status_code=201)
    def schedule(body:ScheduleInput,wid=wid_dep,user=user_dep,db=db_dep):
        team = owned(db,Team,body.team_id,wid)
        if db.scalar(select(func.count()).select_from(ScheduledRun).where(ScheduledRun.workspace_id==wid,ScheduledRun.status=="pending"))>=20:
            raise HTTPException(409,"Pending schedule limit reached (20)")
        row = ScheduledRun(workspace_id=wid,user_id=user.id,team_id=team.id,team_version=team.version,fingerprint=snapshot_fingerprint(db,team),prompt=body.prompt,due_at=body.due_at)
        db.add(row); db.commit()
        return schedule_data(row)

    @router.delete("/schedules/{schedule_id}",status_code=204)
    def cancel_schedule(schedule_id:str,wid=wid_dep,db=db_dep):
        row = owned(db,ScheduledRun,schedule_id,wid)
        changed = db.execute(update(ScheduledRun).where(ScheduledRun.id==row.id,ScheduledRun.status=="pending").values(status="cancelled"))
        if not changed.rowcount:
            db.rollback(); raise HTTPException(409,"Schedule already dispatched or finished. Use the run's cancellation control.")
        db.commit(); return Response(status_code=204)

    return router
