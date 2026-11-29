"""
VehicleGPT mini demo (fully local, no cloud).
Flow: question -> small model writes a SQL query -> SQLite runs it -> small model explains the result.
Needs: Ollama running locally + `ollama pull qwen2.5:1.5b`, and `pip install requests`.
"""
import os
import random
import re
import sqlite3
import time
from datetime import datetime, timedelta

import requests

DB = "vehicle.db"
MODEL = "qwen2.5:1.5b"          # try qwen2.5:0.5b if you need it faster
OLLAMA_URL = "http://localhost:11434/api/generate"

# Mimic a small embedded board: CPU only, 2 threads, small context
LLM_OPTIONS = {"temperature": 0, "num_gpu": 0, "num_thread": 2, "num_ctx": 2048}

SCHEMA = """Table signals(ts TEXT, speed_kmph REAL, battery_temp_c REAL, soc_pct REAL,
                      energy_wh_per_km REAL, drive_mode TEXT)   -- drive_mode is 'city' or 'highway'
Table events(ts TEXT, type TEXT, detail TEXT)   -- type is 'BATTERY_OVERHEAT' or 'ADAS_DISENGAGE'
ts format: 'YYYY-MM-DD HH:MM:SS'"""


# ---------- 1. Fake vehicle data (stands in for CAN / CARLA / recorded logs) ----------
def build_db():
    if os.path.exists(DB):
        os.remove(DB)
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE signals(ts TEXT, speed_kmph REAL, battery_temp_c REAL, soc_pct REAL, "
                "energy_wh_per_km REAL, drive_mode TEXT)")
    con.execute("CREATE TABLE events(ts TEXT, type TEXT, detail TEXT)")
    con.execute("CREATE INDEX idx_sig_ts ON signals(ts)")
    con.execute("CREATE INDEX idx_ev_ts ON events(ts)")

    now = datetime.now().replace(second=0, microsecond=0)
    for d in range(14, -1, -1):                      # last 15 days
        day = (now - timedelta(days=d)).replace(hour=0, minute=0)
        recent_penalty = 25 if d <= 7 else 0         # energy use rises in the last week
        for start_hour in (8, 18):                   # two trips per day
            mode = random.choice(["city", "highway"])
            soc = 90.0
            for m in range(60):
                ts = day + timedelta(hours=start_hour, minutes=m)
                if ts > now:
                    continue
                base = 140 if mode == "city" else 170
                speed = random.gauss(35 if mode == "city" else 95, 6)
                temp = random.gauss(32, 1.0)
                # simulate an overheating build-up 3 days ago, evening trip
                if d == 3 and start_hour == 18 and m >= 48:
                    temp = 38 + (m - 48) * 2.5
                    if m == 59:
                        con.execute("INSERT INTO events VALUES (?,?,?)",
                                    (ts.strftime("%Y-%m-%d %H:%M:%S"), "BATTERY_OVERHEAT",
                                     "Battery temp above 60C"))
                soc -= 0.4
                con.execute("INSERT INTO signals VALUES (?,?,?,?,?,?)",
                            (ts.strftime("%Y-%m-%d %H:%M:%S"), round(speed, 1), round(temp, 1),
                             round(soc, 1), round(base + recent_penalty + random.gauss(0, 5), 1), mode))
        if d == 1:                                   # ADAS events yesterday
            for hh, mm in [(8, 12), (8, 41), (18, 25)]:
                ts = day + timedelta(hours=hh, minutes=mm)
                con.execute("INSERT INTO events VALUES (?,?,?)",
                            (ts.strftime("%Y-%m-%d %H:%M:%S"), "ADAS_DISENGAGE", "Lane assist disengaged"))
    con.commit()
    con.close()


# ---------- 2. Local model call ----------
def ask_llm(prompt, max_tokens=150):
    opts = dict(LLM_OPTIONS, num_predict=max_tokens)
    r = requests.post(OLLAMA_URL, json={"model": MODEL, "prompt": prompt,
                                        "stream": False, "options": opts}, timeout=300)
    return r.json()["response"].strip()


# ---------- 3. Safety: the AI can only run read-only SELECT queries ----------
def safe_sql(text):
    sql = re.sub(r"```(sql)?", "", text, flags=re.I).strip().rstrip(";")
    banned = ("insert", "update", "delete", "drop", "alter", "attach", "pragma", "create", ";")
    if not sql.lower().startswith("select") or any(b in sql.lower() for b in banned):
        raise ValueError("Blocked unsafe query: " + sql)
    return sql


# Pre-tested, read-only queries. The model never writes SQL; it only picks one.
TEMPLATES = {
    "adas_yesterday": "SELECT ts FROM events WHERE type='ADAS_DISENGAGE' "
                      "AND date(ts)=date('now','localtime','-1 day') ORDER BY ts",
    "max_temp": "SELECT battery_temp_c, ts FROM signals "
                "WHERE ts >= datetime('now','localtime','-{days} days') "
                "ORDER BY battery_temp_c DESC LIMIT 1",
    "energy_by_mode": "SELECT drive_mode, ROUND(AVG(energy_wh_per_km),1) "
                      "FROM signals GROUP BY drive_mode",
    "energy_trend": "SELECT CASE WHEN ts >= datetime('now','localtime','-7 days') "
                    "THEN 'last7' ELSE 'before' END AS period, "
                    "ROUND(AVG(energy_wh_per_km),1) FROM signals GROUP BY period",
    "before_overheat": "SELECT (SELECT MAX(ts) FROM events WHERE type='BATTERY_OVERHEAT'), "
                       "MIN(battery_temp_c), MAX(battery_temp_c) FROM signals "
                       "WHERE ts BETWEEN datetime((SELECT MAX(ts) FROM events "
                       "WHERE type='BATTERY_OVERHEAT'),'-10 minutes') "
                       "AND (SELECT MAX(ts) FROM events WHERE type='BATTERY_OVERHEAT')",
}


def route(q):
    """Pick a query. Fast keyword rules first, small model only as a fallback."""
    t = q.lower()
    if "adas" in t:
        return "adas_yesterday", "rule"
    if "overheat" in t:
        return "before_overheat", "rule"
    if ("highest" in t or "max" in t) and "temp" in t:
        return "max_temp", "rule"
    if "increase" in t or "trend" in t or "efficiency" in t or "range" in t:
        return "energy_trend", "rule"
    if "compare" in t or ("city" in t and "highway" in t):
        return "energy_by_mode", "rule"
    labels = ", ".join(TEMPLATES)
    prompt = (f"Pick the ONE best label for the question. Labels: {labels}.\n"
              f"Reply with only the label.\nQuestion: {q}\nLabel:")
    words = ask_llm(prompt, max_tokens=8).split()
    label = words[0].strip(".,'\"").lower() if words else ""
    return (label if label in TEMPLATES else None), "SLM"

def format_answer(label, rows):
    if not rows or rows[0][0] is None:
        return "No matching data found."
    if label == "adas_yesterday":
        times = ", ".join(r[0][11:16] for r in rows)
        return f"ADAS disengaged {len(rows)} time(s) yesterday, at {times}."
    if label == "max_temp":
        return f"Highest battery temperature was {rows[0][0]} C, recorded at {rows[0][1]}."
    if label == "energy_by_mode":
        parts = ", ".join(f"{m}: {v} Wh/km" for m, v in rows)
        return f"Average energy use -> {parts}."
    if label == "energy_trend":
        d = dict(rows)
        if "last7" in d and "before" in d:
            change = (d["last7"] - d["before"]) / d["before"] * 100
            word = "increased" if change > 0 else "decreased"
            return (f"Energy use per km {word} by {abs(change):.1f}% in the last 7 days "
                    f"({d['last7']} vs {d['before']} Wh/km before).")
        return "Not enough history to compare."
    if label == "before_overheat":
        t, lo, hi = rows[0]
        return (f"Battery overheat warning at {t}. In the 10 minutes before it, "
                f"temperature rose from {lo} C to {hi} C.")
    return "No answer available."


def answer(question):
    t0 = time.time()
    label, path = route(question)
    t1 = time.time()
    if label is None:
        print(f"\nQ: {question}\nCould not match this question to a known query.")
        return
    m = re.search(r"(\d+)\s*day", question)
    days = int(m.group(1)) if m else 7
    sql = TEMPLATES[label].format(days=days)

    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)   # read-only connection
    rows = con.execute(sql).fetchall()
    con.close()
    t2 = time.time()

    text = format_answer(label, rows)
    print(f"\nQ: {question}\nRouted by: {path} -> {label}\nA: {text}")
    print(f"Time -> route: {t1 - t0:.2f}s | search: {t2 - t1:.3f}s | TOTAL: {t2 - t0:.2f}s")


if __name__ == "__main__":
    build_db()
    questions = [
        "Show all ADAS disengagement events from yesterday.",
        "What was the highest battery temperature in the last 4 days?",
        "Compare average energy consumption between city and highway driving.",
        "Has energy use per km increased in the last 7 days compared to before?",
        "What happened before the battery overheating warning?",
        "How hot did the battery get recently?",
    ]
    for q in questions:
        try:
            answer(q)
        except Exception as e:
            print(f"\nQ: {q}\nError: {e}")
    print("\nNow run `ollama ps` in another terminal to see the model's memory use.")