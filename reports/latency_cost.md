## latency_cost  (2026-12-19 21:53)

| latency (seconds) | n | p50 | p95 | max |
|---|---|---|---|---|
| all server turns | 10 | 1.0 | 1.65 | 1.65 |
| server: followup | 3 | 1.44 | 1.48 | 1.48 |
| server: next | 5 | 0.86 | 1.65 | 1.65 |
| server: redirect | 2 | 1.0 | 1.32 | 1.32 |
| voice-to-voice (browser) | 5 | 1.02 | 1.7 | 1.7 |

| purpose | model | calls | avg s | tokens in/out | USD |
|---|---|---|---|---|---|
| score | openai/gpt-oss-120b | 6 | 1.34 | 8575/3649 | 0.0035 |
| turn | openai/gpt-oss-20b | 13 | 0.75 | 14596/2847 | 0.0019 |
| score | qwen/qwen3.8-27b | 2 | 1.62 | 2682/1440 | 0.0016 |
| plan | openai/gpt-oss-120b | 2 | 1.43 | 6762/869 | 0.0015 |
| report | openai/gpt-oss-120b | 2 | 1.2 | 2850/890 | 0.001 |
| turn | qwen/qwen3.8-27b | 1 | 0.38 | 740/52 | 0.0002 |

Mean LLM cost per completed session: $0.0049 over 2 sessions (STT billed separately at $0.04/hour of audio).
