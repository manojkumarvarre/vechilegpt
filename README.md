# VehicleGPT: an offline assistant for vehicle data (prototype)

Ask a vehicle questions in plain English and get answers from its own recorded data, with **no internet or cloud**.
Built by TeamAvanthi for Tata Elxsi Teliport Season 4 (Case Study 5: on-device SLM/LLM for vehicle information).

> **Status:** working prototype on simulated data. Real vehicle connections (CAN, SOME/IP, etc.) are design only and are not implemented.

## The problem
Modern vehicles record a lot of data about the battery, driver-assist events and faults, but only experts can read it. The case study asked for an assistant that runs inside the vehicle on small hardware (about 2 GB RAM), answers in under 2 seconds, keeps weeks of history, and can never interfere with safety-critical functions.

## How it works
```
Question -> Router -> Pre-written read-only SQL query -> SQLite database -> Plain-English answer
              |
              +-- common questions: keyword rules (instant)
              +-- unusual wording: small local model (Ollama, qwen2.5:1.5b) picks the query
```
- `build_db()` creates 15 days of **simulated** driving data (speed, battery temperature, charge, energy use, ADAS and overheat events).
- The router chooses one of a few **pre-tested, read-only queries**. The model never writes SQL.
- The database connection is opened read-only, so the assistant cannot change data.

### Design decision (what I learned from testing)
My first version let the 1.5B model write the SQL itself. In my test, 2 of 4 answers were wrong (for example, it returned the same average for city and highway driving). Switching to pre-written queries made answers exact and much faster, and the model is now only a fallback for unusual wording.

## Results (my laptop, CPU-only, limited to 2 threads)
| Measure | Result |
|---|---|
| Model memory (`ollama ps`) | 1.1 GB |
| Common questions (rules + SQL) | under 10 ms |
| Unusual wording (model fallback) | about 4 s, including model start-up |
| Test questions answered correctly | 6 of 6 (my own test set, simulated data) |

Example output (excerpt):

Q: Has energy use per km increased in the last 7 days compared to before?
Routed by: rule -> energy_trend
A: Energy use per km increased by 26.0% in the last 7 days (188.3 vs 149.5 Wh/km before).
Time -> route: 0.00s | search: 0.001s | TOTAL: 0.00s

Q: How hot did the battery get recently?
Routed by: SLM -> max_temp
A: Highest battery temperature was 65.5 C, recorded at 2026-10-29 18:59:00.
Time -> route: 4.10s | search: 0.001s | TOTAL: 4.11s

Memory check (ollama ps):
NAME            SIZE      PROCESSOR    CONTEXT
qwen2.5:1.5b    1.1 GB    100% CPU     2048

## Limitations
- Simulated data only; no real CAN, SOME/IP, Android VHAL, QNX or camera input.
- Not tested on embedded hardware (for example Raspberry Pi); numbers come from a laptop.
- The keyword rules are simple and will miss many phrasings; the fallback model is slow on CPU.
- Only 6 test questions, written by me.
- Storage for 8 weeks is an estimate, not a measurement.

## Run it
1. Install [Ollama](https://ollama.com) and run `ollama pull qwen2.5:1.5b`.
2. Install Python 3 and the requirement: `pip install -r requirements.txt`.
3. Run `python vehiclegpt_demo.py`.

## Possible next steps
- Feed real or recorded CAN logs instead of simulated data.
- Test on a Raspberry Pi or an ARM virtual machine.
- Replace keyword rules with a better lightweight router and test on a larger question set.

## What I learned
i have learned using the Ai tools efficiently for our daily purposes and making the real world problems looks easier to solve

## Note on AI assistance
The script was written with help from an AI assistant (Claude). I ran it, tested it, and edited it.
