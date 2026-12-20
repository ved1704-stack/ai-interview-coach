"""Latency + cost eval from what real sessions logged (no new API calls).

Server turn latency = answer received -> next question text ready (analysis + follow-up/next question).
Voice-to-voice = candidate stops speaking -> first audio of the interviewer's reply (measured in the browser).
Seeded demo sessions are excluded.

    python -m evals.run_latency
"""
import statistics

from evals.common import save, table


def pct(v, p):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    return round(v[min(len(v) - 1, int(round(p * (len(v) - 1))))], 2)


def main():
    from app import db
    db.init_db()
    real = "session_id IN (SELECT session_id FROM sessions WHERE is_demo=0)"
    srv = db.q(f"SELECT path, t_total, t_analyze, t_llm, t_stt FROM latency_log WHERE {real} AND path != 'client' "
               "AND t_total IS NOT NULL")
    cli = db.q(f"SELECT t_total, t_tts FROM latency_log WHERE {real} AND path='client' AND t_total IS NOT NULL")
    rows, res = [], {}
    groups = {"all server turns": [r["t_total"] for r in srv]}
    for r in srv:
        groups.setdefault(f"server: {r['path']}", []).append(r["t_total"])
    groups["STT (Whisper)"] = [r["t_stt"] for r in srv if r["t_stt"]]
    groups["voice-to-voice (browser)"] = [r["t_total"] for r in cli]
    for name, v in groups.items():
        if not v:
            continue
        res[name] = {"n": len(v), "p50": pct(v, .5), "p95": pct(v, .95), "max": round(max(v), 2)}
        rows.append([name, len(v), res[name]["p50"], res[name]["p95"], res[name]["max"]])

    use = db.q(f"SELECT purpose, model, SUM(prompt_tokens) pt, SUM(completion_tokens) ct, SUM(cost_usd) cost, "
               f"COUNT(*) n, AVG(seconds) s FROM llm_usage WHERE {real} GROUP BY purpose, model ORDER BY cost DESC")
    sess = db.q(f"SELECT s.session_id, s.level, s.quick, SUM(u.cost_usd) cost FROM sessions s JOIN llm_usage u "
                f"ON u.session_id=s.session_id WHERE s.is_demo=0 AND s.status='completed' GROUP BY s.session_id")
    per = [r["cost"] for r in sess if r["cost"]]
    res["llm_usage"] = use
    res["cost_per_completed_session"] = {"n": len(per), "mean_usd": round(statistics.mean(per), 4) if per else None}
    md = (table(["latency (seconds)", "n", "p50", "p95", "max"], rows) + "\n\n"
          + table(["purpose", "model", "calls", "avg s", "tokens in/out", "USD"],
                  [[u["purpose"], u["model"], u["n"], round(u["s"] or 0, 2), f"{u['pt']}/{u['ct']}",
                    round(u["cost"] or 0, 4)] for u in use])
          + (f"\n\nMean LLM cost per completed session: ${statistics.mean(per):.4f} over {len(per)} sessions"
             " (STT billed separately at $0.04/hour of audio)." if per else ""))
    save("latency_cost", res, md)


if __name__ == "__main__":
    main()
