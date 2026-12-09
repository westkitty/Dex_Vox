# Spoken roundtable in Dex Vox

Spoken roundtable is separate from the text-only Director. It can turn a typed
or recorded cue into a line, or ask the paired local model to draft one reply
in the selected character’s voice and style. The draft is text until you
choose **Render these words** and then **Play this line**. It does not listen
continuously, automatically carry earlier turns into model context, or speak by
itself. A build that predates typed cues only offers **Record a cue**.

## Try it in the MacBook Dock app

1. Open the Dex Vox Dock icon and go to **Live Talk → Spoken roundtable**.
   End any conversation or translation first. Use **Playback** in Audio
   settings to choose headphones. If a selected device disconnected, choose
   a replacement or explicitly accept system defaults before retrying.
2. Pick two different characters with distinct approved Voice Shelf
   assignments. Check the listening confirmation only if you have heard and
   want to use **both** assignments. Keep the turn limit at two and choose
   **Set up spoken round**. If a voice is absent or no longer approved, fix
   that exact assignment in Voice Shelf; no other voice takes its place.
   To include three characters, choose **Third speaker** before confirming.
   It must be a different approved voice, and the cap rises to at least
   three so nobody is omitted. Changing the cast or turn cap resets consent.
3. Choose **Type a cue**. Type “The first reading is ready.” To hear that
   exact line, select **Render these words**, then **Play this line**. To
   hear a reply instead, choose **Draft a reply as the character** when
   available, edit the draft if needed, then render and play. Typing alone
   never asks for the mic, sends the text, renders, or starts playback.
4. The second character should become available **after** the first line
   finishes. Choose **Use last played line as cue** to put the exact played
   words into an editable cue for the next character. Nothing is shared with
   the model until you choose **Draft a reply as the character**. The draft
   still needs its own Render and Play. You can also start with a blank cue. To test the
   microphone instead, choose **Record a cue**, allow Brave access only
   if you want it, then stop and select **Draft the words**. Nothing plays
   without the same render and play steps.
5. To check interruption, play a line long enough to interrupt before it
   ends. Click **Interrupt**: old audio should stop, and the same speaker
   should remain next after cleanup. Choose **End and clear round** and
   confirm playback and browser capture indicators are off. If anything
   keeps playing or capturing, close the Dex Vox window and record which
   step failed rather than trying to start another round over it.

Take this walk with real physical headphones and the exact voices you want.
A browser pass with substitute fixture sounds cannot confirm Tiger’s
likeness or the real audio route. No transcript or note is saved by the
roundtable; the configured voice engine may retain the audio it renders.
Use a neutral line, or skip playback if you don’t want a generated clip.

Record only simple observations: correct first and second voices, output
from the intended device, no playback before **Play**, interruption kept
the same next speaker, and both audio and capture stopped on **End**. No
transcript, clip, or device labels need to be shared.

## Maintainer checks

```sh
python3 -m unittest discover -s tests -p 'test_spoken_roundtable*.py'
# With an already installed browser and Playwright:
DEX_SPOKEN_ROUNDTABLE=1 bash scripts/voice_browser_ci.sh tests/roundtable_app_browser.cjs
node tests/spoken_roundtable_browser.cjs
```

Every selected voice assignment (two, or three with the optional third speaker) and its current approval is checked
before synthesis and before handing off audio. The round advances only on
a current playback receipt matching generation, sample count and checksum.
Interruption rejects stale results and waits for the output and worker to
stop. Fixtures verify this contract and the actual browser controls, not
acoustic playback quality, physical-device routing, or voice likeness.
Continuous multi-character conversation is not implemented here.
