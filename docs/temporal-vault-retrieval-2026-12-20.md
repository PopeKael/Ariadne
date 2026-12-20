# Temporal Vault retrieval acceptance

## Cause

The production planner identified personal project history, but passed
`What did we work on last week?` to retrieval without resolving dates.
The meaningful tokens were `last`, `week`, and `work`. The original hybrid
search scored 816 passages across 59 candidate documents. Its quality gate
rejected every passage for an underspecified temporal query without a named
entity or exact phrase. The two diversity passes recorded 1,632 quality
suppression checks. Embedding succeeded. No numerical score cutoff caused
the rejection. The highest-ranked passages included unrelated YouTube records.

## Behaviour

The application resolves date windows in the server's local timezone before
ranking. Calendar weeks start Monday. Yesterday is the previous local date.
The past seven days includes today and the preceding six dates. Explicit
ISO and English month-name ranges include both endpoints. Results report the
resolved window and source-date provenance.

The dated search filters catalogue records by source chronology, then ranks
bounded Markdown passages by subject and work evidence. It excludes
unrelated external articles from broad work summaries and suppresses
duplicate passages. Filesystem modification and ingestion timestamps are not
event dates. A source date describes the record and cannot independently
establish when every activity in a long conversation occurred.

Home supplies the resolved dates and evidence to the selected provider.
Historical years alone do not trigger live web search. Standalone dated
requests exclude unrelated conversation summaries and current world state.
An evidence check removes unsupported blanket negative claims.

## Production acceptance

On 20 December 2026, server timezone SE Asia Standard Time, browser Chat
with Always use my Vault returned cited passages for all four queries.

| Query | Inclusive window | Verified evidence |
| --- | --- | --- |
| Yesterday | Dec 19 | Continue Ariadne handover describes the 36m 47s Wan render and its visual results. The Vault lifecycle note describes the GPT-OSS/Nomic handoff. |
| Last week | Dec 7–13 | AI Wrist Terminal records describe component investigation and a bench prototype plan. Garage Alchemy records discuss Gary's workflow and Slopcore. Market sell-off explanation distinguishes AI capability from infrastructure profitability. |
| Past seven days | Dec 14–20 | Quick Capture Design records tag parsing and layout checks. Camera Project Setup records commits and unresolved ONVIF 401. Ariadne Companion Animation describes proposed visual components. |
| Explicit Dec 14–19 | Dec 14–19 | Quick Capture, camera sync, production workflow comparison and companion design records support the answer. |

The answers were compared with the cited Markdown lines. These are bounded
summaries of recorded discussions and plans, not exhaustive project activity
logs. The source catalogue can contain long conversations and imperfect
titles. Conclusions about completion require explicit evidence.

Focused temporal, evidence-routing, Home source-routing and existing retrieval
tests passed. No Vault files or indexes were rebuilt or ingested. Roll back by
reverting the temporal retrieval and evidence-boundary commits and restarting
Ariadne normally.
