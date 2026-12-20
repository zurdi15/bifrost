import json
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts.engine import push_devices
from app.auth.deps import require_operate_if_identity
from app.config import settings
from app.db import get_session, session_scope
from app.models import AlertRule
from app.notify import catalog, channels
from app.notify.render import render

router = APIRouter()

NOTIFIERS = ("inbox", "push", "ntfy", "webhook", "telegram")
MATCH_MAX_KEYS = 10


def _rule_to_dict(rule: AlertRule) -> dict:
    return {
        "id": rule.id,
        "name": rule.name,
        "kind": rule.kind,
        "min_severity": rule.min_severity,
        "notifier": rule.notifier,
        "target": rule.target,
        "cooldown_s": rule.cooldown_s,
        "enabled": rule.enabled,
        "match": json.loads(rule.match_json) if rule.match_json else None,
    }


@router.get("/alert-rules")
def list_rules(session: Session = Depends(get_session)) -> list[dict]:
    return [_rule_to_dict(r) for r in session.scalars(select(AlertRule).order_by(AlertRule.id))]


@router.get("/alert-kinds")
def alert_kinds() -> list[dict]:
    """What a rule can match on, for the UI picker: every catalogue topic
    with the worst severity it can reach and a label in the hub's locale."""
    index = 0 if settings.notify_locale.lower().startswith("es") else 1
    return [
        {"topic": spec.topic, "severity_hint": spec.severity_hint, "label": spec.label[index]}
        for spec in catalog.SPECS.values()
    ]


class RuleCreate(BaseModel):
    name: str
    kind: str = "*"
    min_severity: str = "warning"
    notifier: str
    target: str = ""
    cooldown_s: int = 300
    match: dict | None = None


def _validate_match(match: dict | None) -> None:
    if match is None:
        return
    if len(match) > MATCH_MAX_KEYS:
        raise HTTPException(status_code=422, detail="match takes at most 10 keys")
    for key, value in match.items():
        values = value if isinstance(value, list) else [value]
        if not all(isinstance(v, str | int | float | bool) for v in values):
            raise HTTPException(
                status_code=422, detail=f"match.{key} must be a scalar or a list of scalars"
            )


def _validate(kind: str, notifier: str, target: str, min_severity: str, match: dict | None) -> None:
    if not catalog.valid_kind(kind):
        raise HTTPException(status_code=422, detail=f"unknown kind {kind}")
    if notifier not in NOTIFIERS:
        raise HTTPException(
            status_code=422, detail=f"notifier must be one of {', '.join(NOTIFIERS)}"
        )
    if notifier != "inbox" and not target.strip():
        raise HTTPException(status_code=422, detail=f"a {notifier} rule needs a target")
    if notifier == "push" and not (target.strip() == "*" or target.strip().isdigit()):
        raise HTTPException(
            status_code=422, detail="a push rule targets * (every phone) or a device id"
        )
    if min_severity not in ("info", "warning"):
        raise HTTPException(status_code=422, detail="min_severity must be info or warning")
    _validate_match(match)


@router.post("/alert-rules", status_code=201, dependencies=[Depends(require_operate_if_identity)])
def create_rule(body: RuleCreate, session: Session = Depends(get_session)) -> dict:
    _validate(body.kind, body.notifier, body.target, body.min_severity, body.match)
    rule = AlertRule(
        name=body.name,
        kind=body.kind,
        min_severity=body.min_severity,
        notifier=body.notifier,
        target="" if body.notifier == "inbox" else body.target.strip(),
        cooldown_s=body.cooldown_s,
        match_json=json.dumps(body.match) if body.match else None,
    )
    session.add(rule)
    session.flush()
    return _rule_to_dict(rule)


class RulePatch(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    kind: str | None = None
    target: str | None = None
    min_severity: str | None = None
    cooldown_s: int | None = None
    # {} clears the condition; omitted leaves it alone.
    match: dict | None = None


@router.patch("/alert-rules/{rule_id}", dependencies=[Depends(require_operate_if_identity)])
def patch_rule(rule_id: int, body: RulePatch, session: Session = Depends(get_session)) -> dict:
    rule = session.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="rule not found")
    changes = body.model_dump(exclude_none=True)
    match = changes.pop("match", None)
    _validate(
        changes.get("kind", rule.kind),
        rule.notifier,
        changes.get("target", rule.target),
        changes.get("min_severity", rule.min_severity),
        match,
    )
    for field, value in changes.items():
        setattr(rule, field, value)
    if match is not None:
        rule.match_json = json.dumps(match) if match else None
    session.flush()
    return _rule_to_dict(rule)


@router.delete(
    "/alert-rules/{rule_id}",
    status_code=204,
    dependencies=[Depends(require_operate_if_identity)],
)
def delete_rule(rule_id: int, session: Session = Depends(get_session)) -> None:
    rule = session.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="rule not found")
    session.delete(rule)


@router.post("/alert-rules/{rule_id}/test", dependencies=[Depends(require_operate_if_identity)])
async def test_rule(rule_id: int) -> dict:
    """Render a fixed sample through the rule's channel; no inbox row."""
    with session_scope() as session:
        rule = session.get(AlertRule, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="rule not found")
        session.expunge(rule)
    if rule.notifier == "inbox":
        return {"sent": False}
    data = {"uuid": "test-node", "node_name": "test-node", "status": "offline"}
    rendered = render("node.status", data)
    assert rendered is not None
    view = {
        "id": 0,
        "ts": int(time.time()),
        "topic": "node.status",
        "status": rendered.status,
        "severity": rendered.severity,
        "category": rendered.category,
        "channel": rendered.channel,
        "title": rendered.title,
        "body": rendered.body,
        "project": rendered.project,
        "host": rendered.host,
        "url": rendered.url,
        "tag": rendered.tag,
        "data": data,
    }
    targets = [rule.target]
    if rule.notifier == "push" and rule.target == "*":
        with session_scope() as session:
            targets = push_devices(session)
        if not targets:
            raise HTTPException(status_code=409, detail="no phone has a push subscription")
    try:
        for target in targets:
            await channels.send(rule.notifier, target, view)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"delivery failed: {exc}") from exc
    return {"sent": True}
