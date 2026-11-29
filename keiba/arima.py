"""有馬記念シミュレーター (中山 芝2500m 内回り).

出走馬の能力・適性を入力し、展開 (ペース)・枠順・馬場・当日の不確実性を乱数で振って
何万回もレースを走らせ、勝率・連対率・複勝率や組み合わせ馬券の確率を数える。
1 回分のレースは race_anim と同じ形式の台本にして、実況アニメーションで再生できる。

能力値は利用者の主観で入れる前提のパラメータであり、係数もコースの傾向を表す目安の値。
実際のレース結果を予測する統計モデルではない。

コースの特徴として織り込んでいるもの:
- 外回り 3 コーナー手前からスタートし、ゴール板前を 2 回通る (コーナー 6 回)
  → 外枠ほど距離ロスが大きい。後方から運ぶ馬は内に潜れるので枠の影響が小さい
- 直線 310m と短い → 追込は届きにくく、逃げ・先行が粘りやすい
- 2500m の長丁場 → スタミナ不足は大きく失速。ハイペースや道悪で差が広がる
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np
import pandas as pd

from keiba import race_anim

DISTANCE = 2500
LAP_M = 1667          # 中山芝内回り 1 周の長さ (アニメーション表示用)
STYLES = ("逃げ", "先行", "差し", "追込")
CONDITIONS = ("良", "稍重", "重", "不良")
WET_LEVEL = {"良": 0.0, "稍重": 0.35, "重": 0.7, "不良": 1.0}
BASE_TIME = {"良": 153.5, "稍重": 154.8, "重": 156.3, "不良": 158.0}   # 能力 115 の馬の目安
PACE_LABELS = ("スロー", "ミドル", "ハイ")

# 列名 (日本語) とその既定値. 入力表とCSVはこの列で扱う
COLUMNS = {
    "馬番": None, "馬名": "", "性別": "牡", "年齢": 4, "脚質": "先行",
    "能力": 115, "スタミナ": 6, "瞬発力": 6, "道悪": 5, "調子": 3, "単勝オッズ": None,
}

# 架空の出走馬 (実在馬ではない). 出走表が決まったら書き換えて使う
DEFAULT_FIELD = [
    # 馬名, 性別, 年齢, 脚質, 能力, スタミナ, 瞬発力, 道悪, 調子
    ("ミヤビノカガリビ", "牡", 4, "先行", 121, 8, 7, 6, 3),
    ("フユノコンパス", "牡", 3, "差し", 120, 7, 9, 4, 4),
    ("ハツユキエトワール", "牝", 4, "差し", 118, 6, 9, 5, 3),
    ("グランアストラム", "牡", 5, "先行", 119, 9, 5, 8, 3),
    ("サイレントマーチ", "牡", 6, "逃げ", 116, 8, 4, 7, 3),
    ("ヨゾラノカネ", "牡", 4, "追込", 117, 7, 10, 4, 3),
    ("ナギサノスピカ", "牝", 3, "先行", 117, 6, 8, 5, 4),
    ("リュウセイフラッグ", "牡", 5, "差し", 116, 8, 7, 6, 2),
    ("カゼマチテラス", "牡", 7, "先行", 114, 9, 4, 9, 3),
    ("オリオンヴェール", "牡", 4, "逃げ", 115, 7, 5, 5, 4),
    ("シロガネノツバサ", "牡", 6, "追込", 114, 8, 8, 6, 2),
    ("トウカイドウタビジ", "セ", 5, "差し", 113, 9, 6, 7, 3),
    ("アマツノシルベ", "牝", 5, "先行", 113, 5, 7, 4, 3),
    ("クレナイラプソディ", "牡", 4, "差し", 112, 7, 7, 5, 3),
    ("ボウネンノカネ", "牡", 8, "追込", 110, 8, 6, 6, 3),
    ("ハツモウデジェット", "牡", 3, "逃げ", 112, 5, 6, 5, 3),
]


def default_field() -> pd.DataFrame:
    rows = [dict(zip(["馬名", "性別", "年齢", "脚質", "能力", "スタミナ", "瞬発力", "道悪", "調子"], r))
            for r in DEFAULT_FIELD]
    df = pd.DataFrame(rows)
    df.insert(0, "馬番", np.arange(1, len(df) + 1))
    df["単勝オッズ"] = np.nan
    return df[list(COLUMNS)]


def frame_numbers(n: int) -> np.ndarray:
    """JRA の枠番の割り当て. 9 頭以上では外の枠から 2 頭ずつになる (例: 14 頭 → 1, 2 枠が 1 頭)."""
    if n <= 8:
        return np.arange(1, n + 1)
    base, extra = divmod(n, 8)
    sizes = [base + (1 if f > 8 - extra else 0) for f in range(1, 9)]
    return np.repeat(np.arange(1, 9), sizes)


def weight_carried(sex: str, age: int) -> float:
    """有馬記念の定量: 3 歳 56kg / 4 歳以上 58kg, 牝馬は 2kg 減."""
    w = 56.0 if age <= 3 else 58.0
    return w - 2.0 if sex == "牝" else w


def clean_field(field: pd.DataFrame) -> pd.DataFrame:
    """入力表を検証して整える. 馬名の空行は除き、馬番を 1 から振り直す."""
    df = field.copy()
    for col, default in COLUMNS.items():
        if col not in df:
            df[col] = default
    df = df[df["馬名"].astype(str).str.strip().replace("nan", "") != ""].reset_index(drop=True)
    if len(df) < 2:
        raise ValueError("出走馬を 2 頭以上入力してください")
    if len(df) > 18:
        raise ValueError("出走できるのは 18 頭までです (有馬記念はフルゲート 16 頭)")
    bad = sorted(set(df["脚質"]) - set(STYLES))
    if bad:
        raise ValueError(f"脚質は {'/'.join(STYLES)} のどれかにしてください: {bad}")
    for col, (lo, hi) in {"能力": (80, 140), "スタミナ": (1, 10), "瞬発力": (1, 10),
                          "道悪": (1, 10), "調子": (1, 5), "年齢": (2, 12)}.items():
        v = pd.to_numeric(df[col], errors="coerce").fillna(COLUMNS[col])
        df[col] = v.clip(lo, hi)
    df["性別"] = df["性別"].where(df["性別"].isin(["牡", "牝", "セ"]), "牡")
    df["単勝オッズ"] = pd.to_numeric(df["単勝オッズ"], errors="coerce")
    df["馬番"] = np.arange(1, len(df) + 1)
    df["枠番"] = frame_numbers(len(df))
    df["斤量"] = [weight_carried(s, int(a)) for s, a in zip(df["性別"], df["年齢"])]
    return df


# ---------------------------------------------------------------- シミュレーション本体

@dataclass
class SimResult:
    field: pd.DataFrame        # 入力 (整形済み)
    times: np.ndarray          # 走破タイム (回数 × 頭数)
    last3f: np.ndarray         # 上がり3F (回数 × 頭数)
    pace: np.ndarray           # ペース指数 (回数,)  -1 スロー 〜 +1 ハイ
    condition: str

    @property
    def n_sims(self) -> int:
        return len(self.pace)

    @property
    def ranks(self) -> np.ndarray:
        """着順 (1 始まり)."""
        return self.times.argsort(axis=1).argsort(axis=1) + 1

    def pace_label(self) -> np.ndarray:
        return np.where(self.pace < -0.33, PACE_LABELS[0], np.where(self.pace > 0.33, PACE_LABELS[2], PACE_LABELS[1]))


def simulate(field: pd.DataFrame, condition: str = "良", n_sims: int = 10_000, seed: int | None = 0) -> SimResult:
    """n_sims 回レースを走らせる. 各回の走破タイムと上がり3Fを返す."""
    if condition not in CONDITIONS:
        raise ValueError(f"馬場は {CONDITIONS} のどれか")
    df = clean_field(field)
    rng = np.random.default_rng(seed)
    n = len(df)
    wet = WET_LEVEL[condition]

    style_idx = df["脚質"].map(STYLES.index).to_numpy()
    rating = df["能力"].to_numpy(float)
    stamina = df["スタミナ"].to_numpy(float)
    kick = df["瞬発力"].to_numpy(float)
    mud = df["道悪"].to_numpy(float)
    form = df["調子"].to_numpy(float)
    frame = df["枠番"].to_numpy(float)
    kg = df["斤量"].to_numpy(float)

    # --- 展開: 前に行きたい馬が多いほどハイペース. 逃げ馬の出方 (出遅れ・控える) で毎回揺れる
    front = np.array([1.0, 0.45, 0.1, 0.0])[style_idx]
    push = (front[None, :] * rng.uniform(0.5, 1.3, (n_sims, n))).sum(axis=1)
    # 標準的な 16 頭 (逃げ 2・先行 6・差し 6・追込 2) の圧力を基準にする
    typical = 0.9 * (2 * 1.0 + 6 * 0.45 + 6 * 0.1) * n / 16
    pace = np.tanh((push - typical) / 1.6 + rng.normal(0, 0.45, n_sims))  # (n_sims,)
    pace_c = pace[:, None]

    # --- 走破タイムへの寄与 (秒, 小さいほど速い)
    ability = -(rating - 115) * 0.09 + (kg - 57) * 0.1 - (form - 3) * 0.18
    # 脚質 × ペース: ハイペースは前が苦しく、スローは前が残る. 直線が短いので後方一気は不利
    pace_eff = np.array([0.75, 0.35, -0.3, -0.6])[style_idx]
    course_eff = np.array([-0.15, -0.1, 0.1, 0.45])[style_idx]
    # 枠: コーナー 6 回で外枠は距離ロス. 後方の馬は内に潜れるので半分
    gate = (frame - 1) * 0.055 * np.array([1.0, 1.0, 0.6, 0.45])[style_idx]
    # スタミナ: 2500m で 6 未満は失速. ハイペース・道悪で増幅
    stamina_cost = np.clip(6.5 - stamina, 0, None) ** 1.3 * 0.22 * (1 + 0.6 * np.clip(pace_c, 0, None) + 0.8 * wet)
    # 瞬発力: スローの上がり勝負ほど効く. 道悪では切れが鈍る
    kick_eff = -(kick - 5.5) * 0.09 * (1 + 0.8 * np.clip(-pace_c, 0, None)) * (1 - 0.5 * wet)
    mud_eff = -(mud - 5) * 0.16 * wet
    noise = rng.normal(0, 0.8, (n_sims, n))
    # 不利 (出遅れ・進路が塞がる): 後ろの馬ほど起きやすい
    trouble_p = np.array([0.03, 0.04, 0.07, 0.09])[style_idx]
    trouble = (rng.random((n_sims, n)) < trouble_p) * rng.exponential(0.7, (n_sims, n))

    perf = (ability + pace_eff * pace_c + course_eff + gate + stamina_cost + kick_eff + mud_eff
            + noise + trouble)
    race_noise = rng.normal(0, 0.6, (n_sims, 1)) - 0.6 * pace_c  # ハイペースは全体時計が速い
    times = BASE_TIME[condition] + race_noise + perf

    # --- 上がり3F: ハイペースほど全体にかかり、後ろの馬・瞬発力のある馬ほど速い
    base_l3f = 35.2 + 1.4 * wet + 0.9 * pace_c
    l3f_style = np.array([0.7, 0.35, -0.2, -0.5])[style_idx]
    last3f = (base_l3f + l3f_style - (kick - 5.5) * 0.12 * (1 - 0.5 * wet)
              + 0.35 * (perf - perf.mean(axis=1, keepdims=True)) + rng.normal(0, 0.2, (n_sims, n)))
    return SimResult(df, times, last3f, pace, condition)


# ---------------------------------------------------------------- 集計

def summarize(res: SimResult, takeout: float = 0.2) -> pd.DataFrame:
    """馬ごとの勝率・連対率・複勝率など. 想定オッズ = 控除率を引いた勝率の逆数."""
    ranks = res.ranks
    df = res.field
    win = (ranks == 1).mean(axis=0)
    top2 = (ranks <= 2).mean(axis=0)
    top3 = (ranks <= 3).mean(axis=0)
    out = pd.DataFrame({
        "枠番": df["枠番"], "馬番": df["馬番"], "馬名": df["馬名"], "脚質": df["脚質"], "斤量": df["斤量"],
        "勝率": win, "連対率": top2, "複勝率": top3, "平均着順": ranks.mean(axis=0),
        "想定オッズ": np.where(win > 0, (1 - takeout) / np.maximum(win, 1e-9), np.nan),
        "単勝オッズ": df["単勝オッズ"],
    })
    out["期待値"] = out["勝率"] * out["単勝オッズ"]
    out["想定オッズ"] = out["想定オッズ"].clip(upper=999.9).round(1)
    out = out.sort_values(["勝率", "複勝率"], ascending=False).reset_index(drop=True)
    marks = ["◎", "○", "▲", "△", "△"]
    out.insert(0, "印", [marks[i] if i < len(marks) else "" for i in range(len(out))])
    return out


def pace_summary(res: SimResult) -> pd.DataFrame:
    """ペース別の発生率と、そのペースでの脚質別勝率."""
    labels = res.pace_label()
    winners = res.ranks.argmin(axis=1)
    styles = res.field["脚質"].to_numpy()[winners]
    rows = []
    for p in PACE_LABELS:
        m = labels == p
        row = {"ペース": p, "発生率": m.mean()}
        for s in STYLES:
            row[f"{s}が勝つ割合"] = (styles[m] == s).mean() if m.any() else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def combo_table(res: SimResult, kind: str = "馬連", top: int = 10) -> pd.DataFrame:
    """馬連 / 馬単 / 三連複 / 三連単 の出現率上位. 想定配当 = 100 円あたり (控除率 25% として)."""
    k = 2 if kind in ("馬連", "馬単") else 3
    ordered = kind in ("馬単", "三連単")
    nums = res.field["馬番"].to_numpy()
    first_k = nums[res.times.argsort(axis=1)[:, :k]]
    if not ordered:
        first_k = np.sort(first_k, axis=1)
    counts = Counter(map(tuple, first_k.tolist()))
    sep = "→" if ordered else "-"
    names = dict(zip(nums, res.field["馬名"]))
    rows = [{"組み合わせ": sep.join(map(str, c)), "馬名": " / ".join(names[i] for i in c),
             "確率": cnt / res.n_sims, "想定配当": int(round(75 * res.n_sims / cnt, -1))}
            for c, cnt in counts.most_common(top)]
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 1 回分の実況台本

def race_script(res: SimResult, i: int = 0) -> dict:
    """i 回目のシミュレーションをアニメーション台本にする (race_anim の形式)."""
    df = res.field
    summary = summarize(res)
    mark_of = dict(zip(summary["馬番"], summary["印"]))
    race = pd.DataFrame({
        "course": "中山", "race_number": 11, "surface": "芝", "distance": DISTANCE,
        "track_condition": res.condition, "race_class": "G1 有馬記念",
        "horse_number": df["馬番"], "horse_name": df["馬名"], "frame_number": df["枠番"],
        "odds": df["単勝オッズ"], "mark": df["馬番"].map(mark_of), "stake": 0.0,
    })
    script = race_anim._build(race, res.times[i], res.last3f[i], mode="simulation",
                              note=f"{res.n_sims:,} 回のうち {i + 1} 回目の展開 ({res.pace_label()[i]}ペース)")
    script["title"] = f"有馬記念 (G1) 中山 芝2500m 内回り {res.condition}"
    script["lap_m"] = LAP_M
    script["events"] = _arima_commentary(script, res, i)
    return script


def _arima_commentary(script: dict, res: SimResult, i: int) -> list[dict]:
    events = script["events"]
    events[0] = {"t": 0.0, "text": f"暮れの中山、グランプリ有馬記念！ {len(script['horses'])}頭がいっせいにスタート！"}
    P = np.array(script["positions"])
    dt = script["dt"]
    horses = script["horses"]

    def leader_t(dist: float) -> tuple[float, np.ndarray]:
        f = int(np.argmax(P.max(axis=0) >= dist))
        return f * dt, (-P[:, f]).argsort()

    # 1 周目のスタンド前 (ゴール板を 1 回目に通過する地点)
    t1, rank = leader_t(DISTANCE - LAP_M)
    pace = res.pace_label()[i]
    events.append({"t": t1, "text": f"1周目のスタンド前、大歓声が上がります！ 先頭は{horses[rank[0]]['num']}番"
                   f"{horses[rank[0]]['name']}、{pace}ペースで流れています。"})
    # 3 コーナー: 後ろの馬がまくりにかかる
    t2, rank = leader_t(DISTANCE - 800)
    f2 = int(round(t2 / dt))
    gain = P[:, f2] - P[:, max(f2 - int(6 / dt), 0)]
    mover = int(np.argmax(np.where(np.isin(np.arange(len(horses)), rank[:3]), -np.inf, gain)))
    events.append({"t": t2, "text": f"3コーナー、{horses[mover]['num']}番{horses[mover]['name']}が"
                   "外からまくって進出！ 中山の短い直線に向けて各馬が動きます！"})
    return sorted(events, key=lambda e: (e.get("final", False), e["t"]))
