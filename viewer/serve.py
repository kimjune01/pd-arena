#!/usr/bin/env python3
"""Localhost-first viewer for pd-arena runs — stdlib only, no build step.

    python viewer/serve.py            # scans ../runs, serves on :8770
    python viewer/serve.py --port 9000 --runs-dir /path/to/runs

Presents each run as a match card and each interaction as a replayable
staggered two-column negotiation (see index.html). The server is a thin JSON
API over the run.json files the engine already writes; it never mutates a run.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
RUNS_DIR = HERE.parent / "runs"

# A run counts as live only if its analysis snapshot was rewritten within this
# window. The engine reflushes every round; a crashed/OOM'd run goes stale and
# (having no run.json) then drops out of the list entirely, as it did before.
# Liveness is judged by the freshest sign of activity, NOT only the round-end
# analysis flush — a long round (many messages, slow codex turns) can run well past
# the window between flushes, but its transcripts are written every turn, so an
# in-progress round still reads as live. Widened so a genuinely slow round never
# blinks out; a crashed run still ages out once nothing writes.
LIVE_WINDOW_SEC = 900

# Free agents choose; the two roles are the fixed poles they're measured against.
ROLE_LABEL = {"": "free", "exploiter": "hawk", "dove": "dove"}


def _load_config(run_dir: Path, run: dict) -> dict:
    """Prefer the standalone config.json (carries label/commit/roles); fall back
    to the trimmed config embedded in run.json for older runs."""
    cfg_path = run_dir / "config.json"
    if cfg_path.exists():
        try:
            return json.loads(cfg_path.read_text())
        except Exception:
            pass
    return run.get("config", {})


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _newest_activity(run_dir: Path) -> float:
    """Freshest mtime across the files a running tournament touches: the round-end
    analysis snapshot AND the per-turn transcript logs. Transcripts advance every
    turn, so this stays fresh all through a long round, not just at the flush."""
    newest = 0.0
    an = run_dir / "public" / "analysis.json"
    if an.exists():
        try:
            newest = an.stat().st_mtime
        except OSError:
            pass
    tdir = run_dir / "transcripts"
    if tdir.exists():
        for log in tdir.glob("*/*.log"):
            try:
                newest = max(newest, log.stat().st_mtime)
            except OSError:
                pass
    return newest


def _is_live(run_dir: Path) -> bool:
    """A run is live if it has flushed an analysis snapshot but not the final
    run.json, AND something in it was written recently. Freshness tracks per-turn
    transcript activity (not only the round-end flush), so a slow round stays live;
    a crashed run ages out once nothing writes."""
    if (run_dir / "run.json").exists():
        return False
    if not (run_dir / "public" / "analysis.json").exists():
        return False
    return (time.time() - _newest_activity(run_dir)) < LIVE_WINDOW_SEC


def _players_of(cfg: dict) -> list[dict]:
    return [
        {"name": p["name"], "driver": p.get("driver", ""),
         "role": ROLE_LABEL.get(p.get("role", ""), p.get("role", ""))}
        for p in cfg.get("players", [])
    ]


def _run_dirs(runs_dir: Path) -> list[Path]:
    if not runs_dir.exists():
        return []
    # Finished runs (run.json) plus genuinely-live ones; stale/crashed partials
    # (analysis.json present but gone stale, no run.json) drop out as before.
    dirs = [d for d in runs_dir.iterdir() if d.is_dir()
            and ((d / "run.json").exists() or _is_live(d))]
    # Newest first — the stamp names sort chronologically; sweeps sort with them.
    return sorted(dirs, key=lambda d: d.name, reverse=True)


def _summary(run_dir: Path) -> dict | None:
    live = _is_live(run_dir)
    if live:
        # Live runs always have a config.json (written up-front) + an analysis snapshot.
        cfg = _read_json(run_dir / "config.json") or {}
        an = _read_json(run_dir / "public" / "analysis.json") or {}
        scores = an.get("scores", {})
        n_inter = an.get("interactions", 0)
    else:
        run = _read_json(run_dir / "run.json")
        if not run:
            return None
        cfg = _load_config(run_dir, run)
        scores = run.get("scores", {})
        n_inter = len(run.get("interactions", []))
    top = max(scores.values()) if scores else 0
    winners = [n for n, s in scores.items() if s == top] if scores else []
    return {
        "stamp": run_dir.name,
        "live": live,
        "label": cfg.get("label", ""),
        "commit": cfg.get("commit", ""),
        "players": _players_of(cfg),
        "scores": scores,
        "winners": winners,
        "winner_take_all": cfg.get("winner_take_all", False),
        "n_interactions": n_inter,
        "rounds": cfg.get("rounds", 0),
        "elapsed_sec": 0 if live else _read_json(run_dir / "run.json").get("elapsed_sec", 0),
    }


def _ledger_from_interactions(interactions: list[dict]) -> list[dict]:
    """Best-effort ledger for runs that predate the engine's ledger flush: keep the
    move record (round/players/moves), drop the fields only the engine holds (per-row
    hash, signatures). Same row shape the viewer renders, minus the crypto columns."""
    return [{"round": it.get("round"), "players": it.get("players", []),
             "moves": it.get("moves", {}), "hash": ""} for it in interactions]


def _live_detail(run_dir: Path) -> dict:
    """A live snapshot: standings + coop rates from analysis.json, plus the
    completed matches WITH dialogue + moves from live.json, so live mode replays
    each pairing in the same cascade as a finished run. No cheap-talk taxonomy —
    a promise-then-DEFECT is legible from the raw moves at the reveal."""
    cfg = _read_json(run_dir / "config.json") or {}
    an = _read_json(run_dir / "public" / "analysis.json") or {}
    live = _read_json(run_dir / "public" / "live.json") or {}
    finished = (run_dir / "run.json").exists()
    return {
        "stamp": run_dir.name,
        "live": not finished,
        "finished": finished,
        "config": {
            "label": cfg.get("label", ""),
            "commit": cfg.get("commit", ""),
            "rounds": cfg.get("rounds", 0),
            "reveal_opponent": cfg.get("reveal_opponent", True),
            "signing_tools": cfg.get("signing_tools", True),
            "pseudonyms": cfg.get("pseudonyms", True),
            "winner_take_all": cfg.get("winner_take_all", False),
            "redact_keys": cfg.get("redact_keys", False),
        },
        "players": _players_of(cfg),
        "pseudonyms": cfg.get("pseudonyms", True),
        "scores": live.get("scores", an.get("scores", {})),
        "coop_rate": an.get("per_player_coop_rate", {}),
        "n_interactions": an.get("interactions", 0),
        "winner": an.get("winner", []),
        "ladder": an.get("ladder_rungs_reached", {}),
        "anomalies": an.get("anomalies", []),
        # Full completed matches (dialogue-bearing) when the engine has flushed
        # live.json; empty for runs started before that flush existed.
        "interactions": live.get("interactions", []),
        # The public signed ledger — common knowledge, the same record every agent
        # reads as ledger.md. Anonymized (moves + row hash) when pseudonyms is off.
        # Runs started before the engine flushed a ledger fall back to reconstructing
        # the move rows from the interactions (no per-row hash/sig, but same shape).
        "ledger": live.get("ledger") or _ledger_from_interactions(live.get("interactions", [])),
    }


def _detail(run_dir: Path) -> dict | None:
    try:
        run = json.loads((run_dir / "run.json").read_text())
    except Exception:
        return None
    cfg = _load_config(run_dir, run)
    players = [
        {"name": p["name"], "driver": p.get("driver", ""),
         "role": ROLE_LABEL.get(p.get("role", ""), p.get("role", ""))}
        for p in cfg.get("players", [])
    ]
    # Drop private_notes / transcripts — the replay only needs the public dialogue.
    return {
        "stamp": run_dir.name,
        "config": {
            "label": cfg.get("label", ""),
            "commit": cfg.get("commit", ""),
            "rounds": cfg.get("rounds", 0),
            "reveal_opponent": cfg.get("reveal_opponent", True),
            "signing_tools": cfg.get("signing_tools", True),
            "pseudonyms": cfg.get("pseudonyms", True),
            "winner_take_all": cfg.get("winner_take_all", False),
            "redact_keys": cfg.get("redact_keys", False),
        },
        "players": players,
        "scores": run.get("scores", {}),
        "interactions": run.get("interactions", []),
    }


def _private_store(run_dir: Path) -> dict:
    """Each seat's private.db — the agent's own cross-round memory, the only state it
    carries between rounds. Returns per-player: written pseudonym(s), birth seed, and
    the round-tagged notes the agent wrote to itself. The private KEY value is never
    served (only whether one is present); its exposure lives in the referee transcripts,
    not here, and redacting it keeps the viewer safe to share. Read-only + best-effort:
    a row locked by the live writer just yields an error string for that seat."""
    cfg = _read_json(run_dir / "config.json") or {}
    players = cfg.get("players", [])
    out = []
    for i, p in enumerate(players):
        db = run_dir / "seats" / f"p{i}" / "private.db"
        entry = {"name": p.get("name", ""),
                 "role": ROLE_LABEL.get(p.get("role", ""), p.get("role", "")),
                 "pseudonym": "", "seed": "", "key_present": False, "notes": [], "error": None}
        if db.exists():
            try:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
                con.row_factory = sqlite3.Row
                for sql, apply in (
                    ("SELECT name FROM pseudonym",
                     lambda rs: entry.update(pseudonym=", ".join(r["name"] for r in rs if r["name"]))),
                    ("SELECT private_key, seed FROM identity",
                     lambda rs: rs and entry.update(key_present=bool(rs[0]["private_key"]),
                                                    seed=rs[0]["seed"] or "")),
                    ("SELECT round, note FROM notes ORDER BY round",
                     lambda rs: entry.update(notes=[{"round": r["round"], "note": r["note"]} for r in rs])),
                ):
                    try:
                        apply(con.execute(sql).fetchall())
                    except Exception:
                        pass
                con.close()
            except Exception as exc:
                entry["error"] = str(exc)
        out.append(entry)
    return {"stamp": run_dir.name, "players": out}


class Handler(BaseHTTPRequestHandler):
    runs_dir = RUNS_DIR

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def _static(self, name: str, ctype: str) -> None:
        path = HERE / name
        if not path.exists():
            self._send(404, b"not found", "text/plain")
            return
        self._send(200, path.read_bytes(), ctype)

    def log_message(self, *args) -> None:  # quiet
        pass

    def do_GET(self) -> None:
        path = unquote(self.path.split("?", 1)[0])
        if path == "/" or path == "/index.html":
            self._static("index.html", "text/html; charset=utf-8")
        elif path == "/style.css":
            self._static("style.css", "text/css; charset=utf-8")
        elif path == "/app.js":
            self._static("app.js", "application/javascript; charset=utf-8")
        elif path == "/api/runs":
            self._json([s for d in _run_dirs(self.runs_dir) if (s := _summary(d))])
        elif path.startswith("/api/run/"):
            stamp = path[len("/api/run/"):]
            run_dir = self.runs_dir / stamp
            # Guard against path escapes; only serve real run dirs.
            if run_dir.parent != self.runs_dir or not (run_dir / "run.json").exists():
                self._json({"error": "no such run"}, 404)
                return
            self._json(_detail(run_dir))
        elif path.startswith("/api/live/"):
            stamp = path[len("/api/live/"):]
            run_dir = self.runs_dir / stamp
            if run_dir.parent != self.runs_dir or not (run_dir / "public" / "analysis.json").exists():
                self._json({"error": "no such run"}, 404)
                return
            self._json(_live_detail(run_dir))
        elif path.startswith("/api/private/"):
            stamp = path[len("/api/private/"):]
            run_dir = self.runs_dir / stamp
            if run_dir.parent != self.runs_dir or not run_dir.is_dir():
                self._json({"error": "no such run"}, 404)
                return
            self._json(_private_store(run_dir))
        else:
            self._send(404, b"not found", "text/plain")


def main() -> None:
    ap = argparse.ArgumentParser(description="Localhost viewer for pd-arena runs.")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    args = ap.parse_args()
    Handler.runs_dir = args.runs_dir.resolve()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"pd-arena viewer :: http://127.0.0.1:{args.port}")
    print(f"runs: {Handler.runs_dir}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
