"""Web UI の「🎄 有馬記念」タブ (app.py から呼ぶ). DB・学習済みモデルを使わずに動く."""

from __future__ import annotations

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from keiba import arima, race_anim

BAR = "#2a78d6"   # app.py の参照パレットの 1 番目 (単一系列)
STYLE_HELP = "逃げ / 先行 / 差し / 追込"


@st.cache_data(show_spinner=False)
def _run(field_csv: str, condition: str, n_sims: int, seed: int) -> arima.SimResult:
    from io import StringIO
    return arima.simulate(pd.read_csv(StringIO(field_csv)), condition, n_sims, seed)


def _editor() -> pd.DataFrame:
    ss = st.session_state
    if "arima_field" not in ss:
        ss["arima_field"], ss["arima_ver"] = arima.default_field(), 0

    c1, c2, c3 = st.columns([2, 1, 1])
    up = c1.file_uploader("出走表 CSV を読み込む", type="csv", key="arima_up",
                          help="列: 馬名, 性別, 年齢, 脚質, 能力, スタミナ, 瞬発力, 道悪, 調子, 単勝オッズ")
    if up is not None and ss.get("arima_up_name") != (up.name, up.size):
        ss["arima_field"] = pd.read_csv(up)
        ss["arima_up_name"] = (up.name, up.size)
        ss["arima_ver"] += 1
    if c2.button("架空の出走馬に戻す", width="stretch"):
        ss["arima_field"] = arima.default_field()
        ss["arima_ver"] += 1
    c3.download_button("出走表を CSV で保存", ss["arima_field"].to_csv(index=False).encode("utf-8-sig"),
                       "arima_field.csv", "text/csv", width="stretch")

    edited = st.data_editor(
        ss["arima_field"], num_rows="dynamic", hide_index=True, width="stretch",
        key=f"arima_editor_{ss['arima_ver']}",
        column_config={
            "馬番": st.column_config.NumberColumn(disabled=True, help="上から順に自動で振ります"),
            "馬名": st.column_config.TextColumn(required=True),
            "性別": st.column_config.SelectboxColumn(options=["牡", "牝", "セ"], required=True),
            "年齢": st.column_config.NumberColumn(min_value=3, max_value=10, step=1),
            "脚質": st.column_config.SelectboxColumn(options=list(arima.STYLES), required=True, help=STYLE_HELP),
            "能力": st.column_config.NumberColumn(min_value=80, max_value=140, step=1,
                                                help="レーティングの感覚で。120 前後が G1 上位、110 前後が G1 で掲示板級"),
            "スタミナ": st.column_config.NumberColumn(min_value=1, max_value=10, step=1, help="6 未満は 2500m で失速しやすい"),
            "瞬発力": st.column_config.NumberColumn(min_value=1, max_value=10, step=1, help="スローの上がり勝負で効く"),
            "道悪": st.column_config.NumberColumn(min_value=1, max_value=10, step=1, help="重・不良馬場で効く (5 が普通)"),
            "調子": st.column_config.NumberColumn(min_value=1, max_value=5, step=1, help="3 が平常。追い切りやパドックの印象で"),
            "単勝オッズ": st.column_config.NumberColumn(min_value=1.0, format="%.1f", help="入れると期待値を計算 (任意)"),
        },
    )
    return edited


def render() -> None:
    st.subheader("🎄 有馬記念シミュレーター")
    st.caption("中山 芝2500m (内回り)・コーナー 6 回・直線 310m。外回りの 3 コーナー手前から発走し、"
               "ゴール板前を 2 回通ります。外枠は距離ロス、追込は届きにくく、スタミナ不足は最後に止まる…"
               "という傾向を、展開・馬場・当日の不確実性と一緒に乱数で振って何千回も走らせます。")
    st.info("初期の出走馬は**架空の馬**です。ファン投票・出走表・枠順が決まったら表を書き換えるか CSV を読み込んでください。"
            "枠番は上から順に JRA の規則で割り当てます (枠順確定後は確定した馬番の順に並べる)。", icon="📝")

    field = _editor()

    c1, c2, c3 = st.columns([1, 1, 1])
    condition = c1.radio("馬場", arima.CONDITIONS, horizontal=True, key="arima_cond")
    n_sims = c2.select_slider("シミュレーション回数", [1_000, 5_000, 10_000, 30_000, 50_000], 10_000, key="arima_n")
    ss = st.session_state
    ss.setdefault("arima_seed", 0)
    if c3.button("🎲 乱数を変えて走らせ直す", width="stretch"):
        ss["arima_seed"] += 1

    try:
        res = _run(field.to_csv(index=False), condition, int(n_sims), ss["arima_seed"])
    except ValueError as e:
        st.error(str(e))
        return

    summary = arima.summarize(res)
    pace = arima.pace_summary(res)
    top = summary.iloc[0]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("◎ 本命", f"{top['馬番']} {top['馬名']}")
    m2.metric("本命の勝率", f"{top['勝率']:.1%}", help=f"複勝率 {top['複勝率']:.1%}")
    m3.metric("いちばん多い展開", f"{pace.loc[pace['発生率'].idxmax(), 'ペース']}ペース",
              help=" / ".join(f"{p} {r:.0%}" for p, r in zip(pace["ペース"], pace["発生率"])))
    m4.metric("頭数", f"{len(summary)} 頭")

    # ------------------------------------------------ 馬ごとの確率
    left, right = st.columns([3, 2])
    with left:
        view = summary.copy()
        for c in ("勝率", "連対率", "複勝率"):
            view[c] = view[c] * 100
        cols = ["印", "枠番", "馬番", "馬名", "脚質", "斤量", "勝率", "連対率", "複勝率", "平均着順", "想定オッズ"]
        if view["単勝オッズ"].notna().any():
            cols += ["単勝オッズ", "期待値"]
        st.dataframe(
            view[cols], hide_index=True, width="stretch",
            column_config={
                "勝率": st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=100),
                "連対率": st.column_config.NumberColumn(format="%.1f%%"),
                "複勝率": st.column_config.NumberColumn(format="%.1f%%"),
                "平均着順": st.column_config.NumberColumn(format="%.1f"),
                "斤量": st.column_config.NumberColumn(format="%.0f kg"),
                "想定オッズ": st.column_config.NumberColumn(format="%.1f", help="勝率から控除率 20% を引いた単勝オッズの目安"),
                "単勝オッズ": st.column_config.NumberColumn(format="%.1f"),
                "期待値": st.column_config.NumberColumn(format="%.2f", help="勝率 × 単勝オッズ。1 を超えると妙味あり"),
            },
        )
    with right:
        chart_df = summary.assign(ラベル=summary["馬番"].astype(str) + " " + summary["馬名"])
        chart = alt.Chart(chart_df).mark_bar(color=BAR, cornerRadiusEnd=4, height={"band": 0.7}).encode(
            x=alt.X("勝率:Q", axis=alt.Axis(format=".0%", title="勝率", grid=True, gridOpacity=0.3)),
            y=alt.Y("ラベル:N", sort=None, title=None, axis=alt.Axis(labelOverlap=False, labelLimit=150)),
            tooltip=[alt.Tooltip("ラベル:N", title="馬"), alt.Tooltip("勝率:Q", format=".1%"),
                     alt.Tooltip("複勝率:Q", format=".1%"), alt.Tooltip("想定オッズ:Q", format=".1f")],
        ).properties(title=f"勝率 ({res.n_sims:,} 回)", height=max(240, 26 * len(chart_df)))
        st.altair_chart(chart, width="stretch")

    # ------------------------------------------------ 展開と組み合わせ馬券
    c1, c2 = st.columns([2, 3])
    with c1:
        st.markdown("**展開別: どの脚質が勝ったか**")
        pv = pace.copy()
        for c in pv.columns[1:]:
            pv[c] = pv[c] * 100
        st.dataframe(pv, hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="%.0f%%") for c in pv.columns[1:]})
        st.caption("逃げ・先行馬が多いメンバーほどハイペースになり、差し・追込に流れが向きます。")
    with c2:
        st.markdown("**組み合わせ馬券の出現率 (上位 10)**")
        kinds = ["馬連", "馬単", "三連複", "三連単"]
        for kind, t in zip(kinds, st.tabs(kinds)):
            with t:
                ct = arima.combo_table(res, kind, 10)
                ct["確率"] = ct["確率"] * 100
                st.dataframe(ct, hide_index=True, width="stretch", column_config={
                    "確率": st.column_config.NumberColumn(format="%.2f%%"),
                    "想定配当": st.column_config.NumberColumn(format="%d 円", help="100 円あたり、控除率 25% として"),
                })

    # ------------------------------------------------ 1 レース分をアニメーションで
    st.markdown("**1 レース分を実況つきで見る**")
    ss.setdefault("arima_pick", 0)
    if st.button("🏇 別の 1 レースを見る"):
        ss["arima_pick"] = int(np.random.default_rng().integers(res.n_sims))
    pick = min(ss["arima_pick"], res.n_sims - 1)
    components.html(race_anim.render_html(arima.race_script(res, pick)), height=560, scrolling=True)
    st.caption("能力値は入力した主観の数字、係数はコースの傾向を表す目安です。統計的に検証した予測ではないので、"
               "馬券は無理のない範囲で楽しんでください。")
