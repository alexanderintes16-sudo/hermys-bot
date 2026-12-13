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

TP_CONFIGS = {
    "A Now: 1:2 + breakeven 1R": {"breakeven_r": 1.0},
    "B 1:1.5 + breakeven 1R": {"rr": 1.5, "rr_floor": False, "breakeven_r": 1.0},
    "C 1:3 + breakeven 1R": {"rr": 3.0, "breakeven_r": 1.0},
    "D 1:2 + breakeven 0.5R": {"breakeven_r": 0.5},
    "E 1:2 + BE, SL 1.0 ATR": {"breakeven_r": 1.0, "sl_atr_mult": 1.0},
    "F 1:2 + BE, SL 2.0 ATR": {"breakeven_r": 1.0, "sl_atr_mult": 2.0},
    "G Half at 1R, rest 1:2": {"partial_r": 1.0},
    "H Half at 1R, rest 1:3": {"rr": 3.0, "partial_r": 1.0},
    "I BE 1R + trail 1.5 ATR, TP 1:4": {"rr": 4.0, "breakeven_r": 1.0, "trail_atr": 1.5},
    "J Half at 1R + trail 2 ATR, TP 1:5": {"rr": 5.0, "partial_r": 1.0, "trail_atr": 2.0},
}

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


def run(symbols, tfs, rr=2.0, configs=None):
    configs = configs or CONFIGS
    rows = []
    for tf in tfs:
        for sym in symbols:
            frames, errs = bt.load_history_frames(
                sym, sorted({tf, *me.higher_timeframes_for(tf)}, key=me.TF_RANK.get))
            if not {tf, *me.higher_timeframes_for(tf)}.issubset(frames):
                print(f"skip {sym} {tf}: {errs}")
                continue
            for name, cfg in configs.items():
                cfg = {"rr": rr, **cfg}
                r = bt.run_backtest(sym, tf, frames, spread_pips=bt.DEFAULT_SPREAD_PIPS[sym], **cfg)
                s = r.stats
                rows.append({"tf": tf, "symbol": sym, "config": name, "trades": s["trades"],
                             "wins": s["wins"], "losses": s["losses"], "be": s.get("breakevens", 0),
                             "in_profit": int((r.trades["R"] > 0).sum()) if not r.trades.empty else 0,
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
                                      in_profit=("in_profit", "sum"), total_r=("total_r", "sum"),
                                      worst_dd=("max_dd_r", "max")).reset_index()
        agg["profit_%"] = (agg["in_profit"] / agg["trades"].where(lambda x: x > 0) * 100).round(1)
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
    ap.add_argument("--exits", action="store_true", help="compare take-profit / exit ideas instead of filters")
    a = ap.parse_args()
    syms = [s.strip() for s in a.symbols.split(",") if s.strip()]
    df = run(syms, [t.strip() for t in a.tf.split(",")], configs=TP_CONFIGS if a.exits else CONFIGS)
    text = ("## Exit comparison (profit_% = trades that closed above 0R)\n" if a.exits
            else "## Filter comparison (R = risk units; 1:2 needs > 33.3% wins)\n")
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
