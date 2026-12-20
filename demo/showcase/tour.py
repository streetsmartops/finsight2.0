#!/usr/bin/env python3
"""
FinSight :: functional showcase tour
====================================

Drives a running FinSight server through the whole config lifecycle, the way
you would present it in an interview, and writes a transcript you can show
afterwards.

    python demo/showcase/tour.py                    # against http://localhost:8000
    python demo/showcase/tour.py --pause            # wait for Enter between acts (live presenting)
    python demo/showcase/tour.py --out docs/showcase/SHOWCASE_RUN.md

Acts
----
1. The miss:      a real question the baseline answers badly (golden case cost-01).
2. The fix:       backtest the anomaly-intent flag -> PASS -> apply as v2 -> re-ask.
3. The guardrail: try to switch off citation verification -> FAIL -> apply refused.
4. The trade-off: a more sensitive detector -> WARN -> needs an explicit acknowledgement.
5. The undo:      roll back to v2; history shows every step.
6. The policy:    what a 75% headroom threshold would change, before anyone commits to it.

Only the standard library is used, so it runs from any Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUESTION = "Why did our cloud spend spike, and where?"

C = {"g": "\033[32m", "y": "\033[33m", "r": "\033[31m", "c": "\033[36m", "b": "\033[1m", "d": "\033[2m", "x": "\033[0m"}
if not sys.stdout.isatty():
    C = {k: "" for k in C}


class Tour:
    def __init__(self, url: str, pause: bool, token: str):
        self.url, self.pause, self.token = url.rstrip("/"), pause, token
        self.md: list[str] = []

    # -- HTTP --------------------------------------------------------------- #
    def call(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method="GET" if body is None else "POST",
                                     headers={"Content-Type": "application/json", "X-Admin-Token": self.token})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    # -- narration ---------------------------------------------------------- #
    def act(self, n: int, title: str, say: str) -> None:
        if self.pause and n > 1:
            input(f"{C['d']}  [Enter] for act {n}…{C['x']}")
        print(f"\n{C['b']}{C['c']}ACT {n} · {title}{C['x']}\n{C['d']}{say}{C['x']}")
        self.md += [f"## Act {n} · {title}", "", f"_{say}_", ""]

    def line(self, text: str, color: str = "", md: str | None = None) -> None:
        print(f"  {C.get(color, '')}{text}{C['x']}")
        self.md.append(f"- {md if md is not None else text}")

    def blank(self) -> None:
        self.md.append("")

    # -- helpers ------------------------------------------------------------ #
    def ask(self) -> list[dict]:
        _, a = self.call("/api/ask", {"question": QUESTION})
        ev = a.get("evidence", [])
        def what(e: dict) -> str:
            m = re.search(r"(\S+) spend for", e["text"])
            return m.group(1) if m else e["source"]
        top = ", ".join(f"{e['id']} ({what(e)})" for e in ev[:3]) or "none"
        hit = any(what(e) == "EKS-Compute" for e in ev[:3])
        self.line(f'Q: "{QUESTION}"', md=f'**Q:** "{QUESTION}"')
        self.line(f"top-3 evidence: {top}", "g" if hit else "r",
                  md=f"Top-3 evidence: {top} → "
                  + ("**EKS-Compute present** ✅" if hit else "**EKS-Compute missing** ⛔"))
        return ev

    def backtest(self, body: dict) -> dict:
        code, r = self.call("/api/config/backtest", body)
        if code != 200:
            self.line(f"backtest error {code}: {r.get('detail')}", "r")
            raise SystemExit(1)
        col = {"PASS": "g", "WARN": "y", "FAIL": "r"}[r["verdict"]]
        changes = ", ".join(f"{c['key']} {c['from']}→{c['to']}" for c in r["changes"])
        self.line(f"candidate: {changes}", md=f"Candidate: `{changes}`")
        self.line(f"verdict: {r['verdict']}", col, md=f"Backtest verdict: **{r['verdict']}**")
        for g in r["gates"]:
            if not g["ok"]:
                self.line(f"  ✕ {g['name']}: {g['active']} → {g['candidate']} ({g['rule']})",
                          "r" if g["severity"] == "blocking" else "y",
                          md=f"Gate failed ({g['severity']}): {g['name']}, {g['active']} → {g['candidate']} ({g['rule']})")
        i = r["impact"]
        self.line(f"golden set {i['eval_pass']['active']} → {i['eval_pass']['candidate']}"
                  + (f" (fixed {', '.join(i['golden_fixed'])})" if i["golden_fixed"] else "")
                  + f" · anomalies flagged {i['anomalies_flagged']['active']} → {i['anomalies_flagged']['candidate']}")
        if i["status_changes"]:
            self.line("capacity status changes: " + ", ".join(f"{s['stream']} {s['from']}→{s['to']}"
                                                               for s in i["status_changes"]), "y")
        return r

    def apply(self, body: dict, expect: int) -> dict:
        code, r = self.call("/api/config/apply", body)
        ok = code == expect
        if code == 200:
            self.line(f"apply → 200, now v{r['version']} ({r['fingerprint']})", "g",
                      md=f"Apply → **200**, active config is now **v{r['version']}** (`{r['fingerprint']}`)")
        else:
            self.line(f"apply → {code}: {r.get('detail')}", "y" if ok else "r",
                      md=f"Apply → **{code}**: {r.get('detail')}")
        if not ok:
            raise SystemExit(f"expected HTTP {expect}, got {code}")
        return r

    # -- the tour ----------------------------------------------------------- #
    def run(self) -> None:
        code, h = self.call("/api/health")
        if code != 200:
            raise SystemExit(f"FinSight is not answering at {self.url} (HTTP {code}). "
                             "Start it with ./demo/showcase/showcase.sh")
        code, cfg = self.call("/api/config")
        if not cfg.get("ui_enabled"):
            raise SystemExit("The control plane is off on this server (FINSIGHT_CONFIG_UI=0).")
        if cfg["version"] != 1:
            raise SystemExit(f"Active config is v{cfg['version']}, not the v1 baseline. "
                             "Restart with ./demo/showcase/showcase.sh --reset for a clean run.")

        self.md += ["# FinSight showcase run", "",
                    "Transcript of `python demo/showcase/tour.py` against a local server started by "
                    "`./demo/showcase/showcase.sh`. Template mode (no LLM key), seed-42 synthetic estate, "
                    "so every number here reproduces exactly.", "",
                    f"Start: config **v{cfg['version']}** (`{cfg['fingerprint']}`), {h['facts_indexed']} facts indexed.", ""]

        self.act(1, "The miss", "An executive asks the most natural cost question. The baseline ranks one "
                 "Observability anomaly and the estate total, and misses the biggest driver (EKS-Compute). "
                 "Golden case cost-01 has been failing for exactly this reason.")
        self.ask()
        self.blank()

        self.act(2, "The fix, proven before it ships", "Candidate: switch on the experimental anomaly-intent "
                 "flag. The backtest replays the 24 golden questions, the labelled incidents, a 30-day forecast "
                 "holdout and an unreliable-LLM drill under both configs.")
        self.backtest({"scenario": "anomaly-intent-boost"})
        self.apply({"scenario": "anomaly-intent-boost", "note": "fix cost-01 ranking", "author": "showcase"}, 200)
        self.ask()
        self.blank()

        self.act(3, "The guardrail", "Someone wants to switch off citation verification to save latency. "
                 "First they try to skip the backtest, then they run it.")
        self.apply({"scenario": "citation-verification-off"}, 409)
        self.backtest({"scenario": "citation-verification-off"})
        self.apply({"scenario": "citation-verification-off"}, 409)
        self.blank()

        self.act(4, "The trade-off", "A FinOps lead wants a more sensitive detector (z 4 → 3). Nothing breaks, "
                 "but alert noise nearly triples, so the gate warns and asks a human to own the decision.")
        body = {"config": {"anomaly_z_threshold": 3.0}}
        self.backtest(body)
        self.apply(body, 409)
        self.apply({**body, "acknowledge_warning": True, "note": "trial: catch smaller spikes",
                    "author": "showcase"}, 200)
        _, o = self.call("/api/overview")
        self.line(f"cockpit now shows {o['anomalies_detected']} anomalies (was 51)", "y")
        self.blank()

        self.act(5, "The undo", "The noise is too much for the on-call team. Roll back to v2: a rollback is a "
                 "new version, so the audit trail keeps every step.")
        code, r = self.call("/api/config/rollback",
                            {"version": 2, "note": "too noisy for on-call", "author": "showcase"})
        self.line(f"rollback → {code}, now v{r['version']} (restores v2)", "g",
                  md=f"Rollback → **{code}**, active config is now **v{r['version']}** (restores v2)")
        _, o = self.call("/api/overview")
        self.line(f"cockpit back to {o['anomalies_detected']} anomalies")
        _, hist = self.call("/api/config/history")
        self.blank()
        self.md += ["| Version | Verdict | Change | Note |", "|---|---|---|---|"]
        for row in reversed(hist["rows"]):
            ch = ", ".join(f"`{c['key']}` {c['from']}→{c['to']}" for c in row["changes"]) or "—"
            self.md.append(f"| v{row['version']} | {row['verdict']} | {ch} | {row['note']} |")
            print(f"  {C['d']}v{row['version']:<2} {row['verdict']:9s} {ch.replace('`', '')}{C['x']}")
        self.blank()

        self.act(6, "The policy question", "Leadership asks: what if we alerted at 75% instead of 80%? The "
                 "backtest answers before anyone commits to it.")
        self.backtest({"scenario": "capacity-threshold-75"})
        self.line("not applied: this one is a decision for the capacity review, with the evidence attached")
        self.blank()

        self.md += ["## Where to look next", "",
                    f"- Control plane: {self.url}/config",
                    f"- Cockpit (now on v{r['version']}): {self.url}/",
                    "- Full backtest report: [docs/backtest/BACKTEST_REPORT.md](../backtest/BACKTEST_REPORT.md)",
                    "- Design: [docs/CONFIG_MANAGEMENT.md](../CONFIG_MANAGEMENT.md)", ""]
        print(f"\n{C['b']}Done.{C['x']} Open {self.url}/config to walk the same story in the UI.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--pause", action="store_true", help="wait for Enter between acts")
    ap.add_argument("--token", default="", help="X-Admin-Token, if FINSIGHT_ADMIN_TOKEN is set on the server")
    ap.add_argument("--out", help="write a markdown transcript here")
    args = ap.parse_args()
    tour = Tour(args.url, args.pause, args.token)
    tour.run()
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text("\n".join(tour.md))
        print(f"transcript -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
