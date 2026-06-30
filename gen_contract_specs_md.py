"""Generate CONTRACT_SPECS.md — per-product roll rules (settlement type, last
trade, First Notice Day) from the exchange table + the engine's computed dates."""
import contract_roll as cr

# Static spec per root (from the exchange contract table). Fields:
#   name, settle ('cash'|'physical'|'fx'), months, close (settlement time),
#   last_trade (exchange last-trade rule), fnd (exchange First Notice Day rule)
SPECS = {
    'ES':  ('E-mini S&P 500', 'cash', 'H,M,U,Z', '9:30 ET', '3rd Friday of contract month', 'N/A — cash-settled'),
    'NQ':  ('E-mini Nasdaq-100', 'cash', 'H,M,U,Z', '9:30 ET', '3rd Friday', 'N/A — cash-settled'),
    'YM':  ('E-mini Dow', 'cash', 'H,M,U,Z', '9:30 ET', '3rd Friday', 'N/A — cash-settled'),
    'RTY': ('E-mini Russell 2000', 'cash', 'H,M,U,Z', '9:30 ET', '3rd Friday', 'N/A — cash-settled'),
    'FDAX':('DAX', 'cash', 'H,M,U,Z', '1:00 CET', '3rd Friday', 'N/A — cash-settled'),
    'GC':  ('Gold', 'physical', 'G,J,M,Q,V,Z', '1:30 ET', '3rd-to-last business day of month', 'Last business day of month prior to delivery'),
    'SI':  ('Silver', 'physical', 'H,K,N,U,Z', '1:25 ET', '3rd-to-last business day', 'Last business day of prior month'),
    'HG':  ('Copper', 'physical', 'all 12', '1:00 ET', '3rd-to-last business day', 'Last business day of prior month'),
    'CL':  ('WTI Crude', 'physical', 'all 12', '2:30 ET', '3 business days before 25th of month prior', 'Business day after last trade (→ roll at last trade)'),
    'NG':  ('Natural Gas', 'physical', 'all 12', '2:30 ET', '3rd-to-last business day of month prior', 'Business day after last trade (→ roll at last trade)'),
    'ZC':  ('Corn', 'physical', 'H,K,N,U,Z', '1:15 CT', 'Business day before the 15th', 'Last business day of month prior'),
    'ZW':  ('Chicago Wheat', 'physical', 'H,K,N,U,Z', '1:15 CT', 'Business day before the 15th', 'Last business day prior'),
    'KE':  ('KC Wheat', 'physical', 'H,K,N,U,Z', '1:15 CT', 'Business day before the 15th', 'Last business day prior'),
    'ZL':  ('Soybean Oil', 'physical', 'F,H,K,N,Q,U,V,Z', '1:15 CT', 'Business day before the 15th', 'Last business day prior'),
    'ZN':  ('10-Yr T-Note', 'physical', 'H,M,U,Z', '12:01 / 2:00 CT', '7th business day preceding last business day of delivery month', 'Last business day of month prior'),
    'ZB':  ('30-Yr T-Bond', 'physical', 'H,M,U,Z', '12:01 / 2:00 CT', '7th business day preceding last business day of delivery month', 'Last business day of month prior'),
    'KC':  ('Coffee', 'physical', 'H,K,N,U,Z', '1:30 ET', 'Immediately before the last notice day', '7 business days before 1st of delivery month'),
    'CC':  ('Cocoa', 'physical', 'H,K,N,U,Z', '12:00 ET', '11th business day preceding last business day of delivery month', '10 business days before 1st of delivery month'),
    'SB':  ('Sugar No. 11', 'physical', 'H,K,N,V', '1:00 ET', 'Last business day of month preceding delivery', 'N/A — ICE notice process (→ roll at last trade)'),
    'LE':  ('Live Cattle', 'physical', 'G,J,M,Q,V,Z', '1:00 CT', 'Last business day of the contract month', 'First business day after last trade (→ roll at last trade)'),
    'GF':  ('Feeder Cattle', 'cash', 'F,H,J,K,Q,U,V,X', '1:00 CT', 'Last Thursday of the month (with exceptions)', 'N/A — cash-settled'),
    'HE':  ('Lean Hogs', 'cash', 'G,J,K,M,N,Q,V,Z', '1:00 CT', '10th business day of the contract month', 'N/A — cash-settled'),
    '6A':  ('AUD/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6B':  ('GBP/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6C':  ('CAD/USD', 'fx', 'H,M,U,Z', '9:16 CT', '1 business day before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6E':  ('EUR/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6J':  ('JPY/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6S':  ('CHF/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6M':  ('MXN/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
    '6N':  ('NZD/USD', 'fx', 'H,M,U,Z', '9:16 CT', '2 business days before 3rd Wednesday', 'N/A — physical FX (→ roll at last trade)'),
}

ORDER = ['ES','NQ','YM','RTY','FDAX','GC','SI','HG','CL','NG','ZC','ZW','KE','ZL',
         'ZN','ZB','KC','CC','SB','LE','GF','HE','6A','6B','6C','6E','6J','6S','6M','6N']


def stop_basis(root):
    kind = cr.STOP_RULES.get(root, ('fnd', 0))[0]
    tag = '**FND**' if kind == 'fnd' else '**LTD**'
    return f"{tag} — {cr.stop_rule_text(root)}"


def main():
    out = []
    out.append("# Contract roll specifications\n")
    out.append("Per-product rules used by the roll-aware backtest. The strategy **stops "
               "trading a contract (no new entries from `blackout`, force-close at `stop`) "
               "and moves to the next** on the *stop* date below.\n")
    out.append("**How the engine picks the stop date:**\n")
    out.append("- **Physically-delivered** products (be flat before a delivery notice) stop at "
               "**First Notice Day (FND)** — computed as the *k*-th trading day before the 1st of "
               "the delivery month (*k*=1 for metals/grains/bonds, **7** for KC, **10** for CC).\n")
    out.append("- **Cash-settled, FX, Sugar, and CL/NG/LE** (whose FND is at/after last trade) stop "
               "at **last trade**, taken as the provider's `.c.0` roll (≤ last trade — flat by last trade).\n")
    out.append("- Business-day math uses each product's **observed trading calendar** (the dates in "
               "its data), so it's exchange-correct without an external holiday list.\n")

    out.append("\n**Caveats:**\n")
    out.append("- The trading calendar is derived from UTC dates in the data, so products with a "
               "Sunday-evening session can show an FND/stop landing on a weekend date — up to ~1 "
               "trading day from the exchange's official business day.\n")
    out.append("- The newest/edge contract per product can be degenerate (stop before activation) "
               "when the continuous series has a stray mislabeled bar; such rows are marked ⚠ below "
               "and don't affect the bulk of the backtest.\n")

    # Master spec table
    out.append("\n## Master table\n")
    out.append("| Root | Product | Settle | Stop basis | Months | Settle close | Exchange last-trade rule | Exchange First Notice Day |")
    out.append("|------|---------|--------|-----------|--------|--------------|--------------------------|---------------------------|")
    for root in ORDER:
        if root not in SPECS:
            continue
        name, settle, months, close, lt, fnd = SPECS[root]
        out.append(f"| {root} | {name} | {settle} | {stop_basis(root)} | {months} | {close} | {lt} | {fnd} |")

    # Computed roll dates appendix (real dates from the engine)
    out.append("\n## Computed roll dates (most recent contracts)\n")
    out.append("Actual dates the engine computes from your data — `activation` (start trading), "
               "`blackout` (no new entries, 3 td before stop), `stop` (force-close & roll).\n")
    for root in ORDER:
        try:
            sched = cr.build_schedule(root, blackout_days=3)
        except Exception as e:
            out.append(f"\n### {root}\n_error: {e}_\n")
            continue
        if not sched:
            out.append(f"\n### {root}\n_no schedule_\n")
            continue
        out.append(f"\n### {root} — {SPECS.get(root, ('?',))[0]}  ({len(sched)} contracts)\n")
        out.append("| Contract | Activation | Blackout (no new entries) | Stop (force-close & roll) |")
        out.append("|----------|-----------|---------------------------|---------------------------|")
        for s in sched[-6:]:
            flag = ' ⚠' if s['stop'] <= s['activation'] else ''
            out.append(f"| {s['contract']}{flag} | {s['activation']} | {s['blackout']} | {s['stop']} |")
        cr.clear_cache()

    text = "\n".join(out) + "\n"
    with open("CONTRACT_SPECS.md", "w", encoding="utf-8") as f:
        f.write(text)
    print(f"Wrote CONTRACT_SPECS.md ({len(text)} chars, {len(ORDER)} products)")


if __name__ == '__main__':
    main()
