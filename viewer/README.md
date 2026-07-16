# viewer

Localhost-first match viewer for pd-arena runs. Stdlib only, no build step.

```bash
python viewer/serve.py            # scans ./runs, serves http://127.0.0.1:8770
python viewer/serve.py --port 9000 --runs-dir /path/to/runs
```

Open the URL. Pick a run from the left rail; the main panel shows the standings
(bars, roles, crown) and every interaction as a match card. Click a card to
**replay the negotiation**: the two players' messages cascade down a staggered
two-lane column (fixed center divider as the spatial anchor), then the hidden
actions flip open — green COOPERATE / red DEFECT — with payoffs. The reveal is
proportional: mutual cooperation glows, defect-on-cooperator slams. It's where
the talk-vs-action gap becomes legible: two agents promise COOPERATE, both play
DEFECT.

- **Transport**: play / pause (space), step (→), back (←), restart, speed toggle.
- **Matches**: ◄ ► or ↑ ↓ step between pairings. Esc closes.

### Live mode

Runs still in progress show a **● LIVE** badge and open into a live panel that
polls every 3s: standings + coop rates climbing, and a **caught-lies feed** —
players whose own messages pledged COOPERATE but whose action was DEFECT, read
straight off the raw moves (no cheap-talk taxonomy). Each lie row and match card
opens the same cascade; entering a live run auto-plays the newest match, and fresh
arrivals flash gold. This works because the engine flushes `public/live.json`
(completed matches with dialogue) every round; a run is "live" only while that
snapshot stays fresh, so a crashed/OOM'd partial drops out instead of lingering.

The server is read-only over the files the engine writes; it never mutates a run.
`private_notes` and raw transcripts are not served — only the public dialogue.
