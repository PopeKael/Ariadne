# Desktop labels and weather location

The desktop startup bubble uses two lines, `Web Ready` and `Hera Ready` when Signal and matching are healthy. It displays `Hera Checking` or `Hera Waiting` while readiness is unknown or pending.

Home previously requested browser geolocation on every page load and kept coordinates only in JavaScript memory. The browser controls permission persistence independently. Home now stores the rounded weather coordinates in that browser origin's local storage after a successful location request. It reuses them on subsequent visits. A denied browser permission clears the saved location when detected. The information refresh button requests a fresh location when permission permits.

The release host is built at `.host-build-msvc/presence-readiness/release/ariadne-host.exe` and installed at `control-plane/host/target-msvc/release/ariadne-host.exe`. The next host launch uses the change. The browser JavaScript syntax check and six weather tests passed. Desktop and browser permission behavior still need visual verification.
