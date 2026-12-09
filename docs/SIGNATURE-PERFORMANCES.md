# Signature performances

A signature is a short, manually reviewed reference for a named character. It points to an exact Recording Desk take. It does not set the character's speaking voice, render a new take, or give a new voice permission to speak.

In **Recording Desk → Signature references**, pick the character and an imported take, choose **Play exact take**, then name and confirm the reference after it finishes. No IDs needed.

## Optional Terminal access

1. In Recording Desk, place and select an existing owner-recorded or manually produced WAV as an imported take for the intended character. The clip should run from 0.1 to 30 seconds. Listen to the selected take before registering it.
2. In the repo checkout on the machine that owns the Desk database, use the private store's path and the character's existing slug. For example, with an existing user-private store:
   ```sh
   python3 -m cast_desk.signature_performance --data "$HOME/.dex-vox-cast" candidates codec
   ```
3. Use the exact `take_id`, `sha256` and top-level `revision` from that result. Run only after reviewing that take:
   ```sh
   python3 -m cast_desk.signature_performance --data "$HOME/.dex-vox-cast" register codec 'TAKE_ID' 'My reviewed reference' --sha256 'SHA256' --revision 'REVISION' --reviewed
   ```
4. Use `list codec` to see existing references or `remove codec REF_ID` to remove only a reference, not the underlying take.

Keep the references in the existing private database outside Git. No new audio is copied. If the source file or actor's defining prompt, identity or pronunciation changes, the old reference is not used in place of current material. References stay in Recording Desk, separate from Voice Shelf approval.
