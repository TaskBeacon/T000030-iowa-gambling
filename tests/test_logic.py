from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from psyflow import reset_trial_counter

from main import _summarize_trials
from src.utils import ALL_DECKS, Controller

ROOT = Path(__file__).resolve().parents[1]


def config(name="config"):
    return yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text(encoding="utf8"))


@pytest.mark.parametrize("deck,net,penalties", list(zip(ALL_DECKS, [-250, -250, 250, 250], [5, 1, 5, 1])))
def test_two_cycles_and_boundary(deck, net, penalties):
    c = Controller.from_dict(config()["controller"])
    c.start_block(0)
    rows = [c.draw_from_deck(deck) for _ in range(9)]
    c.start_block(1)
    rows.extend(c.draw_from_deck(deck) for _ in range(11))
    assert [r["draw_index"] for r in rows] == list(range(1, 21))
    assert [r["loss"] for r in rows[:10]] == [r["loss"] for r in rows[10:]]
    assert sum(bool(r["loss"]) for r in rows) == 2 * penalties
    assert rows[9]["total_money"] == 2000 + net
    assert c.total_money == 2000 + 2 * net


def test_profiles_keep_choice_blind():
    base = config()
    for name in ["config", "config_qa", "config_scripted_sim", "config_sampler_sim"]:
        cfg = config(name)
        assert cfg["controller"] == base["controller"]
        assert cfg["triggers"] == base["triggers"]
        assert cfg["task"]["voice_enabled"] is False
        for stim, spec in cfg["stimuli"].items():
            if stim != "good_bye":
                assert "优势" not in spec.get("text", "")
                assert "adv_rate" not in spec.get("text", "")
                assert "长期" not in spec.get("text", "")


def test_choice_timeout_and_repeated_deck(monkeypatch):
    trial = import_module("src.run_trial")
    cfg = config()
    settings = SimpleNamespace(**cfg["task"], **cfg["timing"], triggers=cfg["triggers"]["map"],
                               subject_id=123, run_mode="sim", block_seed=[21, 22])
    controller = Controller.from_dict(dict(cfg["controller"], enable_logging=False))
    controller.start_block(0)
    answers = iter([("d", .23), (None, 0), ("j", .37), ("d", .30)])
    events = []

    class Unit:
        def __init__(self, unit_label, **kwargs):
            self.label = unit_label

        def add_stim(self, stim):
            return self

        def show(self, **kwargs):
            events.append((self.label, kwargs["duration"], kwargs["onset_trigger"]))
            return self

        def capture_response(self, **kwargs):
            self.response, self.rt = next(answers)
            assert kwargs["timeout_trigger"] == 35
            assert kwargs["response_trigger"] == {"d": 31, "f": 32, "j": 33, "k": 34}

        def get_state(self, name, default):
            return getattr(self, name, default)

        def to_dict(self, row):
            return self

    bank = SimpleNamespace(get=lambda key: key, get_and_format=lambda key, **kw: key)
    monkeypatch.setattr(trial, "StimUnit", Unit)
    monkeypatch.setattr(trial, "set_trial_context", lambda *a, **kw: None)
    reset_trial_counter()
    rows = []
    for i in range(4):
        if i == 2:
            controller.start_block(1)
        rows.append(trial.run_trial(None, None, settings, "free_choice", bank,
                                    controller, None, block_idx=i // 2))
    assert [r["trial_id"] for r in rows] == [1, 2, 3, 4]
    assert [r["schedule_seed"] for r in rows] == [21, 21, 22, 22]
    assert [r["draw_index"] for r in rows] == [1, 0, 1, 2]
    assert [r["balance_before"] for r in rows] == [2000, 2100, 2100, 2150]
    assert [r["balance_after"] for r in rows] == [2100, 2100, 2150, 2100]
    assert rows[1]["timed_out"] and not rows[1]["chosen_deck"]
    assert rows[1]["rt_s"] is rows[1]["advantageous_choice"] is None
    assert events[:3] == [("fixation", [.3, .5], 20), ("feedback", 1.1, 40), ("iti", [.3, .6], 50)]
    summary = _summarize_trials(rows)
    assert summary["adv_rate"] == pytest.approx(1/3)
    assert summary["mean_rt_ms"] == pytest.approx(300)
    assert summary["net_sum"] == 100 and summary["timeout_count"] == 1
    missed = _summarize_trials(rows[1:2])
    assert missed["adv_rate"] is missed["mean_rt_ms"] is None
