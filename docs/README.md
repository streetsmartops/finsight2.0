# FinSight 2.0 — documentation and demo kit

The first row is about the app. Everything else is about the sample site.

| I want to… | Go to |
|---|---|
| **Link my own cost and capacity apps** | The app: [how to use it](app/HOW_TO.md) · [configuration](app/CONFIGURATION.md) · [runbook](app/RUNBOOK.md) · [how it decides](app/METHOD.md) |
| **See it working in 3 minutes** | [Demo video](media/finsight_demo.mp4) (captions + generated voice-over) · [subtitles](media/finsight_demo.srt) · [narration script](media/narration.md) |
| **Run the interview showcase** | `make showcase`, then the [showcase script](SHOWCASE.md) · [last run](showcase/SHOWCASE_RUN.md) |
| **Change a threshold or flag safely** | [Config management](CONFIG_MANAGEMENT.md): flags, backtests, gates, rollback · [backtest report](backtest/BACKTEST_REPORT.md) |
| **Run a live demo** | `./demo/demo.sh --offline`, then the [Presenter guide](../demo/PRESENTER_GUIDE.md) |
| **Publish a public demo** | [GitHub Pages + Hugging Face Space guide](PUBLIC_DEMO.md): auto-deployed from `main` |
| **Get a shareable URL elsewhere** | [Deploy recipes](../demo/deploy/README.md): Render · Fly.io · Cloud Run · VM |
| **Understand the system** | [Architecture](diagrams/ARCHITECTURE.md): context, containers, components, deployment |
| **Follow a number end to end** | [Data flow](diagrams/DATA_FLOW.md): DFD L0/L1, `/api/ask` sequence, fact-card lineage |
| **See specified behaviour** | [BDD flows](diagrams/BDD_FLOWS.md) + [Gherkin features](bdd/) with traceability to tests |
| **Do a specific task** | [How-to guide](HOW_TO.md): use, run, extend, troubleshoot |
| **Learn or teach it** | [Flashcards](flashcards/FLASHCARDS.md) (38 cards, 3 audiences) · [interactive](interactive/flashcards.html) · [Anki CSV](flashcards/finsight_anki.csv) |
| **Brainstorm what's next** | [Ideation mind map](MINDMAP.md) · [interactive](interactive/mindmap.html) · [roadmap](../TODO.md) |

## Regenerating generated files
| Output | Source | Command |
|---|---|---|
| `flashcards/FLASHCARDS.md`, `finsight_anki.csv` | `flashcards/flashcards.json` | `python docs/flashcards/build_flashcards.py` |
| `interactive/*.html` | `flashcards.json`, `MINDMAP.md` | `python docs/interactive/build.py` |
| `backtest/BACKTEST_REPORT.md` | `config/candidates/*.json` | `make backtest` |
| `showcase/SHOWCASE_RUN.md` | `demo/showcase/tour.py` | `make showcase` |
| `media/finsight_demo.*`, `narration.md` | `SCENES` in `demo/video/record_demo.py` | `make video` or `make video-voiced` (server running); add `--publish` to copy here |
