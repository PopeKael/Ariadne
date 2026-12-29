# Image Reference Library integration — accepted assisted workflow

**29 December 2026** · Production acceptance checkpoint.

Ariadne's Create workspace now exposes the independent Image Reference Library (IRL) and Visual Reference Library (VRL). IRL supports discovery, catalogue search, metadata suggestions and explicitly approved filing. VRL remains the separate curated reference library for visual production. Optional selective import connects them without requiring a single merged catalogue.

The assisted IRL workflow uses the local vision model through the existing Rust-host GPU admission mechanism. It reuses saved suggestions, supports selection across pages, validates destinations, verifies archive and catalogue state and retains recovery copies before removing incoming files.

The final corrections addressed conflicting selection/filing paths, verified held-copy cleanup, short approved descriptions requiring explicit acknowledgement and meaningful approved titles incorrectly caught by generated-identifier validation. The underlying filing guards remain in place.

## Production verification

| Batch | Analysis | Filing |
| --- | --- | --- |
| 12 | 12/12 in 1:29 | 12/12 |
| 80 | 80/80 in 9:40 | 78 eligible filed; two validation exceptions later resolved and filed |
| 160 | 160/160 in 19:55 | 160/160; zero destination failures or exclusions |

The final four-page test was performed by the operator after a restart. The UI reported archive, catalogue and recovery verification and source cleanup. Throughput was approximately 7.25–7.47 seconds per image across these runs.

Accepted software revisions: Ariadne [c8a5dc1](https://github.com/PopeKael/Ariadne/commit/c8a5dc1fd34f9e67f2fb89a1dfcb57a3e4bea801), VRL [3d99e83](https://github.com/PopeKael/VRL/commit/3d99e839aead5d32ba3431277719d43167603bd6). The development report recorded clean, synchronized trees; 66 VRL Python, 7 VRL JavaScript and 12 Ariadne Python tests passed, plus Ariadne Create UI checks. This is a record of the accepted source baseline, not a new test performed on the documentation revision.

## Operator and character reference follow-up

The later operator corrections added synchronized gallery pagination, clearer
lifecycle and origin verification labels, metadata-only enrichment, persistent
VRL transfer confirmation and guarded pending-batch recovery. The Create
workspace continues to use separate IRL and VRL catalogues.

VRL now provides structured character profiles, a configurable 15-slot reference
pack with SVG guides, explicit approval and master confirmation, and a compact
master-thumbnail gallery. The Ariadne proxy exposes character routes. The HTTPS
gateway forwards PATCH after a missing handler caused metadata saves to return
HTTP 501 HTML. Correlated request logs and browser-tab drafts support recovery.
See the [VRL development record](https://github.com/PopeKael/VRL/blob/main/docs/DEVELOPMENT-CHARACTER-REFERENCE-2026-12-29.md)
and [save investigation](https://github.com/PopeKael/VRL/blob/main/docs/VRL-SAVE-HTTP.md)
for verification and limitations.

## Regression investigation follow-up

VRL image review now creates or adopts the character profile using the same
identity as character-first creation. The existing Chanya record was adopted
without reimport or a change to its approved master and provenance.

The [regression triage report](REGRESSION-TRIAGE-2026-12-29.md) compares all 21
original failures against upstream. A shutdown routing defect was fixed and
covered by a new test. The full isolated run passed 114/130 modules and four
more passed on controlled reruns. The focused shutdown, gateway and IRL tests
passed 18 tests and 4 subtests. These results do not constitute a full suite pass.

The 12 outstanding modules are `application_shell`, `coding_agent`,
`configuration_persistence`, `home_attachment_retention`, `hermes_pilot`,
`music_generation`, `news_admin_password_real`, `news_service_routes`,
`quick_capture`, `turn_assembly`, `vault_completion` and `vault_v2_controls`.
The report distinguishes existing contract mismatches, sandbox restrictions
and startup timing limitations. Unattended processing remains disabled.

## Boundaries and next work

Assisted ingestion is accepted for ordinary operational use. Unattended processing remains disabled. The existing archive is not being reorganised or fully enriched as part of this checkpoint. VRL production continuity acceptance is separate.

Deferred: top pagination, visible actionable exception resolution, selection across all matching results, separately tested unattended policies and archive metadata enrichment. The historical intermittent cold-start timeout and initiating event of an earlier unexpected filing request are not conclusively explained; retain diagnostics and safeguards.

The complete [20-stage development retrospective and operational acceptance record](https://github.com/PopeKael/VRL/blob/main/docs/DEVELOPMENT-RETROSPECTIVE-2026-12-29.md) is maintained in the VRL repository, alongside [IRL operations](https://github.com/PopeKael/VRL/blob/main/docs/IRL-OPERATIONS.md) and earlier checkpoint reports. This avoids duplicating detailed integration and recovery documentation.
