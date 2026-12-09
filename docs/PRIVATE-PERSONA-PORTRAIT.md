# Private DexGPT portrait

The Voice Chamber supports an optional owner-provisioned **E-Ink Magistrate** portrait for DexGPT only. It does not alter the macOS launcher icon, other characters, voices or microphone state.

On Big Mac, place the exact approved PNG in the Desk's existing data directory as `dexgpt-e-ink-magistrate.png` with mode `0600` and the same owner as the Dex Vox service. The serving code checks the exact length and SHA-256 on a single fixed path and refuses symlinks, public-readable files and modified data. No image bytes are included in the public source checkout. The app loads it only when DexGPT is selected and falls back to the existing phase glyph on a missing file.

The cabinet, status lamp and screen have separate motion tracks. Existing Listen, Think, Speak and Replay states select the tracks; animation does not infer a microphone or playback state. Reduced motion stops motion; Migraine Mode retains the existing art-free display.

The browser fixture does not require owner artwork. A true installation check should compare the downloaded loopback PNG against the approved original and open the selected DexGPT chamber through the existing Dock app.
