"""Local HTTP API for the retail ETL monitor."""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import agent
import monitor


app = FastAPI(title='Retail ETL Diagnostics')
logger = logging.getLogger(__name__)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000, examples=['Why are the figures stale?'])


def status_report() -> monitor.MonitorReport:
    try:
        return monitor.read_status()
    except (OSError, RuntimeError, ValueError):
        logger.exception('Could not read the ETL status')
        raise HTTPException(status_code=503, detail='ETL status is unavailable.') from None


@app.get('/status')
def get_status() -> monitor.MonitorReport:
    return status_report()


@app.post('/diagnose')
def diagnose(body: Question) -> agent.Diagnosis:
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail='Question cannot be blank.')
    try:
        return agent.diagnose(question, status_report)
    except agent.AgentUnavailable as exc:
        logger.warning('Diagnosis failed: %s', exc)
        raise HTTPException(status_code=502, detail=str(exc)) from None
