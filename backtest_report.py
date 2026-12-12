"""
backtest_report.py - compare the signal filters side by side on real history.

    python backtest_report.py                 # 1h and 4h, all 5 symbols
    python backtest_report.py --tf 1h --symbols XAUUSD,EURUSD

Prints a markdown table (and writes it to the GitHub run summary when run in
Actions). EDUCATIONAL USE ONLY: past results do not predict future results.
"""

from __future__ import annotations

import argparse
import os

import pandas as pd

import backtest_engine as bt
import market_engine as me

CONFIGS = {
    "1 Baseline (old rules)": {},
    "2 Strict bigger trend": {"strict_htf": True},
    "3 London/NY hours only": {"sessions_only": True},
    "4 Grade B or better": {"min_grade": "B"},
    "5 Grade A only": {"min_grade": "A"},
    "6 Baseline + breakeven": {"breakeven_r": 1.0},
    "7 Grade A + breakeven": {"min_grade": "A", "breakeven_r": 1.0},
    "8 Strict + London/NY + breakeven": {"strict_htf": True, "sessions_only": True, "breakeven_r": 1.0},
}


def run(symbols, tfs, rr=2.0):
    rows = []
    for tf in tfs:
        for sym in symbols:
            frames, errs = bt.load_history_frames(
                sym, sorted({tf, *me.higher_timeframes_for(tf)}, key=me.TF_RANK.get))
            if not {tf, *me.higher_timeframes_for(tf)}.issubset(frames):
                print(f"skip {sym} {tf}: {errs}")
                continue
            for name, cfg in CONFIGS.items():
                r = bt.run_backtest(sym, tf, frames, rr=rr, spread_pips=bt.DEFAULT_SPREAD_PIPS[sym], **cfg)
                s = r.stats
                rows.append({"tf": tf, "symbol": sym, "config": name, "trades": s["trades"],
                             "wins": s["wins"], "losses": s["losses"], "be": s.get("breakevens", 0),
                             "total_r": round(s["total_r"], 2), "max_dd_r": round(s["max_dd_r"], 2)})
    return pd.DataFrame(rows)


def md(df: pd.DataFrame, index: bool = True) -> str:
    """Small markdown table writer (avoids an extra dependency)."""
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, row in d.iterrows():
        lines.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in row.values) + " |")
    return "\n".join(lines)


def summarize(df: pd.DataFrame, symbols) -> str:
    out = []
    for tf, g in df.groupby("tf"):
        g = g[g["symbol"].isin(symbols)]
        agg = g.groupby("config").agg(trades=("trades", "sum"), wins=("wins", "sum"),
                                      losses=("losses", "sum"), be=("be", "sum"),
                                      total_r=("total_r", "sum")).reset_index()
        agg["win_rate_%"] = (agg["wins"] / (agg["wins"] + agg["losses"]).where(lambda x: x > 0) * 100).round(1)
        agg["avg_r"] = (agg["total_r"] / agg["trades"].where(lambda x: x > 0)).round(3)
        out.append(f"\n### {tf} · {', '.join(symbols)} combined\n")
        out.append(md(agg, index=False))
        out.append(f"\n#### {tf} per symbol\n")
        piv = g.pivot_table(index="config", columns="symbol", values="total_r", aggfunc="sum")
        out.append("Total R per symbol:\n\n" + md(piv.round(2)))
        piv2 = g.assign(wr=(g["wins"] / (g["wins"] + g["losses"]).where(lambda x: x > 0) * 100).round(0)) \
                .pivot_table(index="config", columns="symbol", values="wr", aggfunc="first")
        out.append("\nWin rate % per symbol:\n\n" + md(piv2))
        piv3 = g.pivot_table(index="config", columns="symbol", values="trades", aggfunc="sum")
        out.append("\nTrades per symbol:\n\n" + md(piv3))
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", default="1h,4h")
    ap.add_argument("--symbols", default=",".join(me.SYMBOLS))
    a = ap.parse_args()
    syms = [s.strip() for s in a.symbols.split(",") if s.strip()]
    df = run(syms, [t.strip() for t in a.tf.split(",")])
    text = "## Filter comparison (R = risk units; 1:2 needs > 33.3% wins)\n"
    text += summarize(df, syms)
    best = [s for s in ("XAUUSD", "EURUSD", "GBPUSD") if s in syms]
    if best and len(best) < len(syms):
        text += "\n\n## Best-3 symbols only\n" + summarize(df, best)
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
