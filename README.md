# AboSetta — Data, BI & AI (Month 1 Training Project)

Training project: turn the AboSetta retail backup (JSON) into clean data, a small star-schema warehouse (SQLite), and a FastAPI service exposing KPIs, customer/supplier analytics, a simple forecast and alerts.

- Tasks brief: `docs/HVIA_AboSetta_Month1_Final_Tasks.pdf`
- Raw data: `data/raw/abosetta_backup.json` (fictional names)

> The PDF and the raw JSON are git-ignored: put them in those paths locally before running anything.
- Plan, phases, tasks and tests: [PLAN.md](PLAN.md)

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Status

Planning done — implementation starts with Phase 1 (Data Audit).
