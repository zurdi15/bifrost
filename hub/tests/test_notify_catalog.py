"""The catalogue renders every topic in both locales without leaking."""

import re

import pytest

from app.events import PERSISTED_TOPICS, _severity
from app.notify import catalog
from app.notify.messages import en, es
from app.notify.render import clean_tag, format_duration, render
from app.notify.samples import SAMPLES

TAG_RE = re.compile(r"^[A-Za-z0-9:._/-]{1,120}$")


def test_locales_mirror_each_other():
    assert set(es.MESSAGES) == set(en.MESSAGES)
    assert set(es.WORDS) == set(en.WORDS) and set(es.FIXED) == set(en.FIXED)


def test_every_variant_has_text_and_a_sample():
    variants = {(t, v) for t, spec in catalog.SPECS.items() for v in spec.statuses}
    assert variants == set(es.MESSAGES)
    sampled = {(t, catalog.variant_of(t, d)) for t, d in SAMPLES}
    assert variants <= sampled, variants - sampled


@pytest.mark.parametrize("locale", ["es", "en"])
@pytest.mark.parametrize(
    ("topic", "data"), SAMPLES, ids=[f"{t}-{i}" for i, (t, _) in enumerate(SAMPLES)]
)
def test_samples_render_clean(locale, topic, data):
    rendered = render(topic, data, locale)
    assert rendered is not None
    text = f"{rendered.title}\n{rendered.body}"
    assert "None" not in text and "{" not in text and "[[" not in text
    assert rendered.title and "\n" not in rendered.title and len(rendered.title) <= 200
    assert rendered.status in catalog.STATUSES
    assert rendered.category in catalog.CATEGORIES
    if rendered.tag is not None:
        assert TAG_RE.match(rendered.tag), rendered.tag
    for action in rendered.actions:
        assert set(action) == {"id", "label", "kind", "target", "params", "destructive"}


def test_missing_optional_fields_drop_their_line():
    rendered = render("node.status", {"uuid": "abcdef123456", "status": "offline"}, "es")
    assert rendered.title == "abcdef12 sin conexión"
    assert rendered.body == "El agente dejó de responder."
    finished = render("action.finished", {"id": 1, "kind": "docker.restart", "target": "t"}, "en")
    assert finished.title == "docker.restart done"
    assert finished.body == "t."  # no duration segment, no requested_by line


def test_conditions_pick_status_and_tag():
    assert render("k8s.cronjob.run", {"cronjob": "c", "succeeded": True}, "en").status == "ok"
    failed = render("k8s.cronjob.run", {"cronjob": "c", "namespace": "n", "cluster_id": 1}, "en")
    assert failed.status == "fail" and failed.tag == "cronjob:n/c"
    assert [a["kind"] for a in failed.actions] == ["k8s.cronjob.run"]
    assert failed.actions[0]["target"] == "k8s:1:cronjob:n:c"
    assert render("disk.updated", {"disks": [{"serial": "a"}]}, "en") is None
    assert render("k8s.cluster.discovered", {"created": False}, "en") is None
    assert render("containers.updated", {}, "en") is None


def test_severity_and_persistence_come_from_the_catalogue():
    assert _severity("node.status", {"status": "offline"}) == "warning"
    assert _severity("node.status", {"status": "online"}) == "info"
    assert _severity("action.failed", {}) == "warning"
    assert _severity("backup.overdue", {}) == "warning"
    assert _severity("metrics.live", {}) == "info"
    assert {"deploy.finished", "hub.upgraded", "k8s.workload.failing"} <= PERSISTED_TOPICS
    assert "deploy.started" not in PERSISTED_TOPICS
    assert "notify.created" not in PERSISTED_TOPICS


def test_kind_matching():
    assert catalog.kind_matches("*", "deploy.finished")
    assert catalog.kind_matches("deploy.*", "deploy.finished")
    assert not catalog.kind_matches("deploy.*", "node.status")
    assert catalog.valid_kind("k8s.workload.*") and not catalog.valid_kind("bogus.*")


def test_channel_derivation():
    assert catalog.channel_of("fail", "deploy") == "alerts"
    assert catalog.channel_of("ok", "deploy") == "deploys"
    assert catalog.channel_of("ok", "agent") == "agents"
    assert catalog.channel_of("info", "system") == "info"


def test_helpers():
    assert format_duration(42) == "42 s"
    assert format_duration(312) == "5 min 12 s"
    assert format_duration(3720) == "1 h 2 min"
    assert format_duration(None) is None
    assert clean_tag("clone:x:/srv/my media") == "clone:x:/srv/my_media"
    assert len(clean_tag("x" * 300)) == 120


def test_url_from_public_base(monkeypatch):
    monkeypatch.setattr("app.notify.render.settings.public_url", "https://hub.example/")
    rendered = render("node.status", {"uuid": "u1", "status": "offline"}, "en")
    assert rendered.url == "https://hub.example/nodes/u1"
    assert render("hub.upgraded", {"from": "1", "to": "2"}, "en").url is None
