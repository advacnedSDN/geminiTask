---
name: gemini-bridge
description: >-
  Orchestrate zero-token task submission, background polling collection, and cloud cleanup
  between any local project or Git repository and Gemini Web Tasks via the Google Drive
  Gemini_Bridge three-zone architecture (00_control, 01_inbox, 02_outbox). Use this skill
  when the user asks to delegate a code review, commit/plan audit, architecture design, or
  creative HTML/SVG generation task to Gemini Web, check bridge status, watch for results,
  or collect deliverables from 02_outbox.
---

# Gemini_Bridge Workflow Skill

Use this skill to submit structured tasks to **Gemini Web Task** (`My Drive/Gemini_Bridge/`) from **any** workspace and automatically or manually collect results with minimal/zero LLM token transfer.

- **Bridge Repo Root**: `/home/administrator/project/geminiTask`
- **Cloud Config & Folder IDs**: `/home/administrator/project/geminiTask/config/bridge.yaml`
- **Cloud Engine Contract & Three-State Protocol (`LOCK_` / `OUT_` / `DONE_`)**: read [engine_contract.md](./references/engine_contract.md) before authoring `TASK.md`.

---

## Core Guardrails (Non-Negotiable)

1. **Never edit Gemini Web's fixed prompt** (`prompts/gemini_task_engine.md`); express all task variations via `workspace/00_control/TASK.md` and `workspace/01_inbox/`.
2. **Zero/Minimal Token Transfer**:
   - Prefer the local zero-token CLI (`gemini-bridge` / `PYTHONPATH=src python3 -m bridge`) whenever `.secrets/token.json` or OAuth env vars are configured.
   - If local OAuth is not yet configured and `google-drive` MCP is connected, ALWAYS use path-streaming `uploadFile(localPath=...)` and `downloadFile(localPath=...)` — **never copy large files through LLM context**.
3. **Mandatory Safety Gate**: Always run `PYTHONPATH=/home/administrator/project/geminiTask/src python3 -m bridge check` before uploading anything to Google Drive (verifies `TASK.md` + 0 secrets).
4. **Never commit private tasks**: `workspace/00_control/TASK.md`, `workspace/01_inbox/*`, `workspace/02_outbox/*`, `.secrets/` are gitignored and must never be force-added.
5. **Trash Only**: Cloud cleanup must always move items to Google Drive Trash (30-day recovery), never permanent delete.

---

## Workflow A: Submit a New Task (Step 1 Clean + Step 2 Stage & Upload + Optional Watch)

1. **Inspect Real Inputs First**:
   - For Git commit / branch reviews, inspect the real commits (`git log --stat`) before writing `TASK.md`.
   - Use [stage_git_review.py](./scripts/stage_git_review.py) to stage clean `.md` Diff & module source bundles into `/home/administrator/project/geminiTask/workspace/01_inbox/` without touching the target repo's working tree:
     ```bash
     python3 /home/administrator/project/geminiTask/.agents/skills/gemini-bridge/scripts/stage_git_review.py \
       --repo <target_repo_path> \
       --ref <branch_or_sha> \
       --commits <N> \
       --bundle-dirs <dir1> <dir2>
     ```
   - For pure creative tasks (SVG/HTML/script), keep `01_inbox/` empty (clean old files, preserve `.gitkeep`).
2. **Generate `TASK.md` Aligned 1-to-1 with `gemini_task_engine.md`**:
   - Choose the closest template from `./resources/`:
     - [commit_plan_review.md](./resources/commit_plan_review.md)
     - [code_review.md](./resources/code_review.md)
     - [arch_design.md](./resources/arch_design.md)
     - [creative_artifact.md](./resources/creative_artifact.md)
   - Write to `/home/administrator/project/geminiTask/workspace/00_control/TASK.md`:
     - Use a fresh unique `task_id` (`T{YYYYMMDD}_{TYPE}_{SEQ}`) and `status: ACTIVE_ONCE`.
     - Explicitly state in the Markdown body: (a) whether to read `01_inbox/` and exact file list/roles; (b) exact `OUT_{task_id}_YYYY-MM-DD_*` deliverable names; (c) Google Sheet header row with explicit note **to populate the first sheet (never leave blank)**; (d) external un-uploaded dependency boundary (forbid hallucination).
3. **Validate Offline (Mandatory)**:
   ```bash
   cd /home/administrator/project/geminiTask && PYTHONPATH=src python3 -m bridge check
   ```
4. **Clean Cloud & Upload + Launch Zero-Token Watcher**:
   - **If local OAuth is configured** (`.secrets/token.json` or `GOOGLE_OAUTH_REFRESH_TOKEN` present):
     ```bash
     cd /home/administrator/project/geminiTask && \
     .venv/bin/python -m bridge submit --clean-first --watch-daemon --interval 60
     ```
     *(Pass `--out-dir <target_dir>` if the user wants results delivered directly into the current project instead of default `geminiTask/workspace/02_outbox/`.)*
   - **If local OAuth is not configured yet (MCP fallback)**:
     1. `listFolder` all 3 cloud folders (`config/bridge.yaml` IDs) and `deleteItem` (trash) all stale files;
     2. `uploadFile(localPath=...)` for `TASK.md` → `00_control` and each staged file → `01_inbox`;
     3. Report exact uploaded files and notify the user to wait for the scheduled Gemini Web Task (or trigger manually).

---

## Workflow B: Collect Completed Results (Step 3 Pull + Cloud Clean)

1. **CLI (0 Token)**:
   ```bash
   cd /home/administrator/project/geminiTask && .venv/bin/python -m bridge collect
   ```
   *(Or check an active background watcher via `tail -n 30 /home/administrator/project/geminiTask/workspace/logs/watch_<task_id>.log`.)*
2. **MCP Fallback**:
   1. `listFolder` all 3 cloud folders (`02_outbox`, `00_control`, `01_inbox`).
   2. Download every deliverable in `02_outbox` via `downloadFile(localPath=..., overwrite=true)` — **skip `LOCK_*` and `DONE_*` markers** (export Google Docs as `text/markdown`, Google Sheets as `text/csv`, raw `.html`/`.svg` as-is).
   3. Verify downloaded file sizes/integrity (`wc -l -c`, head preview; flag 0-byte exports immediately before trashing).
   4. Only after downloads succeed, `deleteItem` (trash) all items across `00_control`, `01_inbox`, and `02_outbox` (including `LOCK_*` and `DONE_*`).
   5. Report clickable absolute local paths and key findings summary to the user.

---

## Workflow C: Status Check

- CLI: `.venv/bin/python -m bridge status`
- MCP: `listFolder` on `00_control`, `01_inbox`, `02_outbox` (IDs in `config/bridge.yaml`).
