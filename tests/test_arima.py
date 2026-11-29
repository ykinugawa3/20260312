import numpy as np
import pandas as pd
import pytest

from keiba import arima


def test_frame_numbers_follow_jra_rule():
    assert arima.frame_numbers(8).tolist() == list(range(1, 9))
    assert np.bincount(arima.frame_numbers(16))[1:].tolist() == [2] * 8
    # 14 頭: 1, 2 枠が 1 頭、3〜8 枠が 2 頭
    assert np.bincount(arima.frame_numbers(14))[1:].tolist() == [1, 1, 2, 2, 2, 2, 2, 2]
    assert arima.frame_numbers(18)[-3:].tolist() == [8, 8, 8]


def test_weight_carried():
    assert arima.weight_carried("牡", 3) == 56
    assert arima.weight_carried("牡", 5) == 58
    assert arima.weight_carried("牝", 4) == 56


def test_probabilities_are_consistent():
    res = arima.simulate(arima.default_field(), "良", 4000, seed=1)
    s = arima.summarize(res)
    assert s["勝率"].sum() == pytest.approx(1.0)
    assert s["連対率"].sum() == pytest.approx(2.0)
    assert s["複勝率"].sum() == pytest.approx(3.0)
    assert (s["勝率"] <= s["連対率"]).all() and (s["連対率"] <= s["複勝率"]).all()
    assert s["印"].iloc[0] == "◎"
    pace = arima.pace_summary(res)
    assert pace["発生率"].sum() == pytest.approx(1.0)
    combo = arima.combo_table(res, "三連単", 5)
    assert len(combo) == 5 and combo["確率"].is_monotonic_decreasing


def test_stronger_horse_wins_more():
    field = arima.default_field().head(8).assign(能力=115, スタミナ=7, 瞬発力=6, 道悪=5, 調子=3, 脚質="先行")
    field.loc[3, "能力"] = 125
    s = arima.summarize(arima.simulate(field, "良", 5000, seed=2))
    assert s.iloc[0]["馬番"] == 4


def test_mudder_benefits_from_heavy_ground():
    field = arima.default_field().head(8).assign(能力=115, スタミナ=7, 瞬発力=6, 道悪=5, 調子=3, 脚質="先行")
    field.loc[0, "道悪"] = 10
    win = {c: arima.summarize(arima.simulate(field, c, 8000, seed=3)).set_index("馬番").loc[1, "勝率"]
           for c in ("良", "不良")}
    assert win["不良"] > win["良"] + 0.05


def test_many_front_runners_make_fast_pace():
    base = arima.default_field().assign(脚質="差し")
    fronts = base.copy()
    fronts.loc[:7, "脚質"] = "逃げ"
    slow = arima.simulate(base, "良", 3000, seed=4).pace.mean()
    fast = arima.simulate(fronts, "良", 3000, seed=4).pace.mean()
    assert fast > slow + 0.5


def test_invalid_field():
    with pytest.raises(ValueError):
        arima.simulate(arima.default_field().head(1))
    bad = arima.default_field()
    bad.loc[0, "脚質"] = "まくり"
    with pytest.raises(ValueError):
        arima.simulate(bad)
    # 馬名が空の行は無視される
    blank = pd.concat([arima.default_field(), pd.DataFrame([{"馬名": ""}])], ignore_index=True)
    assert len(arima.simulate(blank, n_sims=10).field) == 16


def test_race_script_is_sane():
    res = arima.simulate(arima.default_field(), "重", 200, seed=5)
    s = arima.race_script(res, 7)
    P = np.array(s["positions"])
    assert P.shape[0] == 16
    assert (np.diff(P, axis=1) >= -1e-6).all()
    assert np.allclose(P[:, -1], arima.DISTANCE, atol=41)
    assert s["lap_m"] == arima.LAP_M
    assert s["events"][-1].get("final")
    assert any("1周目" in e["text"] for e in s["events"])
    winner = min(s["horses"], key=lambda h: h["finish"])
    assert winner["num"] == res.field["馬番"].iloc[res.times[7].argmin()]
