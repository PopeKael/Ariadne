# Operator review corrections

The IRL gallery has synchronized pagination above and below the results.
Selection remains in the existing cross-page selection state. Cards separate
physical location from approval and offer View, Review or Inspect image.

Normal analysis extracts bounded EXIF, IPTC, XMP, generation and companion
metadata. Camera and generation evidence can suggest an inferred origin.
Only the operator can confirm origin. The metadata-only action refreshes
technical evidence without changing approved catalogue fields. Applying an
origin suggestion opens an editable review draft and requires a separate save.

IRL-to-VRL copies retain the IRL metadata and provenance, verify the image
hash and leave VRL reuse approval pending. Transfer receipts are stored in
the catalogue event history and link to the VRL review. Duplicate imports
retain the existing VRL record. Preparation and transfer publish operation
state for the shared activity display.

VRL review uses the shared viewer and a responsive two-column layout.
Reference identity, reuse approval and master selection remain explicit.
Technical provenance and history are available in collapsed panels.

Live checks covered Inbox pagination and selection, archive labels, the
origin verification choices, and the VRL review layout. Transfer integrity,
metadata-only preservation and evidence-aware analysis were tested with
temporary catalogues and images. No production image was transferred,
approved, enriched or filed during verification. Unattended processing
remains disabled.

To roll back, revert the scoped source changes and restart the Ariadne
control plane through its supervisor. Preserve both catalogue databases,
managed images and filing journals.
