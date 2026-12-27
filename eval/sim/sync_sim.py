"""30-day simulation of synchronisation policies for 5 projects (seeded, repeatable).

Events per project: commits (Poisson 0.8/day, waking hours), manifest-changing commits
(20% of commits), new advisories hitting a dependency (0.15/day), dependency releases (1/day).
Cost model (requests): full pipeline run = 65 external requests + 2 LLM calls if repo changed;
conditional poll (ETag/OSV batch) = 1 request; incremental re-scan of changed deps = 3 requests.
"""
import random, statistics as st

DAYS, PROJECTS, SEEDS = 30, 5, 20
H = DAYS * 24

def events(rng):
    ev = []
    for p in range(PROJECTS):
        t = 0.0
        while True:
            t += rng.expovariate(0.8 / 24)
            if t >= H: break
            if 8 <= (t % 24) <= 23:
                ev.append((t, p, "commit_manifest" if rng.random() < 0.2 else "commit"))
        t = 0.0
        while True:
            t += rng.expovariate(0.15 / 24)
            if t >= H: break
            ev.append((t, p, "advisory"))
    return sorted(ev)

def simulate(policy, rng):
    ev = events(rng)
    lat_code, lat_adv = [], []
    req = llm = runs = 0
    if policy == "manual":          # user presses Sync about every 3 days
        syncs = sorted(rng.uniform(0, H) for _ in range(DAYS // 3))
        for t, p, k in ev:
            nxt = next((s for s in syncs if s >= t), None)
            (lat_adv if k == "advisory" else lat_code).append((nxt - t) if nxt else H - t)
        runs = len(syncs) * PROJECTS; req = runs * 65; llm = runs * 2 * 0.6
    elif policy == "daily_cron":    # current HERMES: 07:15 every day (+ startup catch-up)
        syncs = [d * 24 + 7.25 for d in range(DAYS + 1)]
        for t, p, k in ev:
            nxt = next(s for s in syncs if s >= t) if t <= syncs[-1] else H
            (lat_adv if k == "advisory" else lat_code).append(nxt - t)
        runs = DAYS * PROJECTS; req = runs * 65; llm = runs * 2 * 0.6
    elif policy == "naive_event":   # full rerun on every commit + hourly full advisory rerun
        for t, p, k in ev:
            if k == "advisory":
                lat_adv.append(rng.uniform(0, 1))
            else:
                lat_code.append(2 / 60); runs += 1; req += 65; llm += 2
        runs += H * PROJECTS; req += H * PROJECTS * 65; llm += 0
    elif policy == "synchronizer":  # proposed: watch + debounce, early cutoff, conditional polls, risk tiered cadence
        for t, p, k in ev:
            if k == "advisory":
                # shipped critical packages: hourly conditional check; others: every 6h
                tier = 1 if rng.random() < 0.3 else 6
                lat_adv.append(rng.uniform(0, tier))
            else:
                lat_code.append(2 / 60)                      # 2-minute debounce after the last save
                runs += 1
                req += 3 if k == "commit_manifest" else 0     # only changed deps hit the network
                llm += 2 if rng.random() < 0.2 else 0         # early cutoff: LLM only if capabilities changed
        req += PROJECTS * (H / 6)                             # 6-hourly conditional poll (mostly 304 Not Modified)
        req += PROJECTS * 0.3 * H                             # hourly poll for the shipped-critical slice
        req += DAYS * PROJECTS * 15                           # one daily full refresh of slow sources (licenses, scorecard)
        llm += 0
    return st.mean(lat_code) if lat_code else 0, st.mean(lat_adv) if lat_adv else 0, req / DAYS, llm / DAYS, runs / DAYS

rows = {}
for pol in ["manual", "daily_cron", "naive_event", "synchronizer"]:
    res = [simulate(pol, random.Random(s)) for s in range(SEEDS)]
    rows[pol] = [round(st.mean([r[i] for r in res]), 1) for i in range(5)]
print(f"{'policy':14} {'code_stale_h':>12} {'advisory_lag_h':>14} {'requests/day':>13} {'llm_calls/day':>14} {'runs/day':>9}")
for k, v in rows.items():
    print(f"{k:14} {v[0]:>12} {v[1]:>14} {v[2]:>13} {v[3]:>14} {v[4]:>9}")
