# Avatar ground anchoring

The desktop overlay now persists a screen-space ground point. The transparent viewport stays a fixed size across poses. Speech bubbles extend above it, and window origin is recalculated to keep the ground point stationary. Dragging updates the ground point. Legacy top-left positions are migrated using the old idle canvas size, so an old position saved during a speech bubble may have a small initial vertical discrepancy.

Each source is scaled against a standing reference height. A shorter pose can retain the same reference height and render shorter. The optional `geometry` entries in `avatar_states.json` are keyed by asset filename and specify `reference_height` in source pixels, normalized `ground_x` and `ground_y` coordinates, and an optional `scale` multiplier. The defaults are 1536 pixels for PNG and 1344 for WebM, centre horizontally and bottom vertically. Custom artwork may need calibration. Geometry exceeding the viewport can be clipped, so check new assets against the ground guide.

The supplied WebM clips have calibrated ground positions, with a small scale adjustment for idle. Playback sends original canvas dimensions alongside cached frames so cache resolution cannot change the apparent scale. Alpha handling and playback timing are unchanged.

Validation included 57 passing Rust tests, four ignored tests, synthetic standing and crouching geometry, and an offline visual comparison of idle, loading, reading and three working clips. Live Windows transition acceptance remains outstanding. Revert this commit to restore the previous layout and position format. A version 1 saved ground position will need conversion to legacy top-left coordinates by subtracting 84 from x and 300 from y before using the old host.
