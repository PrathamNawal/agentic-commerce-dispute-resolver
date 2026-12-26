import pytest

from ops.attacks import run


def test_every_attack_ends_as_recorded():
    assert len(run.CASES) >= 25
    assert run.failures() == []


def test_runner_catches_a_missing_rule(monkeypatch):
    class NoRules:
        required, rules_fired = False, []

    monkeypatch.setattr(run, "check_escalation", lambda *a: NoRules())
    assert len(run.failures()) >= 20
