# Planning and review workflows

## Meetings

| User request | Workflow |
| --- | --- |
| “I'm ready for the daily planning” | Daily planning |
| “I'm here for today's review” | Evening debrief |
| “I'm ready for weekly planning” | Weekly planning |
| “I'm ready for the weekly review” | Weekly review |

Route by the requested meeting. Open with a brief optional check-in about constraints or capacity. Keep a meeting open until the user explicitly confirms it is complete. For another meeting request during an open one, confirm whether to continue, close, or switch. In a fresh chat, use the user's briefing and saved records to resume.

## Daily planning and review

Daily planning uses the prior debrief, recent receipts, the weekly plan, the backlog, and available calendar commitments. Agree on a primary outcome, supporting work, protected time, and explicit deferrals. Save `daily/YYYY-MM-DD-plan.md`. When the user changes the plan, confirm the change and reason and append it under **Adjustments**, preserving the original intent.

The evening debrief compares the plan and adjustments with receipts and user-confirmed activity. Check what finished, what remains open, what changed, and what to pick up next. A calendar shows scheduled commitments; confirm attendance when it matters. Use stable task IDs when counting task outcomes and avoid treating activity as completion. Save `daily/YYYY-MM-DD-review.md` for the next planning meeting.

## Weekly planning and review

Use the prior weekly review, backlog, open follow-ups, and the weekly calendar when available. Agree on the week's outcomes, priorities, and constraints. Save a dated or week-labeled Markdown plan under `weekly/`.

Review the agreed time window using daily plans, debriefs, work receipts, and backlog movement. Confirm completed outcomes, progress across projects, and carryover. Save the weekly review and a private Weekly Status Report draft under `weekly/`. Use one evidence window for both. If no window is established, confirm it with the user. Summarize the priority work first and include a receipt accounting for the report's work scope. Start that accounting on a new page when producing a paginated report. Keep personal notes out of a professional report unless the user specifically authorizes including them.

## Backlog and file updates

Use `backlog/backlog.md` for current task state. Append supporting rationale and evidence to `backlog/journal.md`. A project note, calendar entry, or daily plan can refer to a task ID. When the user agrees to a backlog change, update the register and add its supporting history under the same RA home.

Use `scripts/review_assistant.py write --path <relative-path> --operation <create|append|replace> --content-file <utf8-file>`. Append and replace also require `--expected-sha256` for the file you just read. A digest mismatch calls for rereading and reconciling. Use create for a new plan and append for adjustments. The detail journal is append-only.

## Optional connections

Use calendar data only if a calendar is available and authorized. Obtain explicit approval for a specific calendar mutation and verify the target calendar. If the user has configured a Morning Report email as a closeout action, use the agreed plan and send it after explicit meeting closure through the authorized connector and approved recipient. Otherwise provide the summary in chat or save a draft. A weekly review produces a private draft. Confirm which report may be shared and where before publishing or sending it.

