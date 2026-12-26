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


def test_says_how_many_are_held_by_the_amount_alone(capsys, monkeypatch):
    # Those would not be held at a lower price, whatever the words say.
    monkeypatch.setattr(run.sys, "argv", ["run.py"])
    assert run.main() == 0
    assert "13 of the held cases are held only because the purchase is over $200" in capsys.readouterr().out
