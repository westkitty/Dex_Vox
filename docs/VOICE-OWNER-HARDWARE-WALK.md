# A short real-mic check for Dex Vox

Use the normal Dex Vox window in Brave on the Mac and headset you plan to
use. This is a quick owner walk, not the [30-minute release gate](../VOICE-RELEASE.md#one-30-minute-physical-acceptance-run).
A synthetic/browser lab run cannot substitute for it.

1. **Set the route.** Plug in or connect your usual headphones. In Live Talk
   choose an already approved voice. In **Audio, conversation and privacy
   settings**, select the intended **Microphone** and **Playback**, turn on
   **Use no history when starting a conversation**, leave spelling hints off,
   and tick **Preview words while I speak**. The route controls are in **Quick Settings**,
   before Start. Use **Check microphone** if you want to observe Brave’s reported
   echo cancellation setting (On, Off, or Not reported); that is not an echo measurement. Check **I’m using headphones**
   only when actually wearing headphones. If a device is still unnamed,
   grant Brave microphone permission at Start, End, select the route, and
   start again. If the preview option or approved voice is missing, call
   that part **blocked**; don’t substitute a fixture.
2. **See draft, then review.** Click **Start conversation**. Say this neutral
   line gradually, for three or four seconds: “The small blue cup is beside
   the window.” Watch for **Draft caption** while you are still talking,
   then **Review what Dex Vox heard** after you pause. Check the final text
   is independently editable. Click **Discard and listen again** and
   verify no reply plays. During the call, the settings pane becomes **Dialogue**.
   Completed exchanges show who said what. The waveform and mic controls stay
   on the other side; **Mute microphone** stops capture without cutting off a
   reply already playing.
3. **Listen and interrupt.** For a neutral test reply, say “Name three small
   animals,” then click **Send corrected message**. Let the first reply
   finish. Check it came through the selected headset and nothing was
   erroneously picked up while you stayed quiet. Send another neutral
   request that will produce a longer reply, then click **Interrupt** while
   the reply is audible: old audio should stop and the app should be
   listening again. If headphone spoken interruption is important, repeat
   and say “Wait” instead of pressing Interrupt; record that result
   separately. Checking a box or pressing a button does not prove spoken
   interruption. These neutral replies may be stored as generated clips
   by DexDiffusion, even with no conversation history; skip sending and
   mark playback/interrupt untested if you don’t want that.
4. **End and check.** Click **End conversation**. Confirm the status says
   **Mic off**, the browser capture indicator clears, and no stale draft
   or audio resumes. Stop if the mic stays active: close that browser
   window and note the failure. Don’t retry over the top of a running call.

Report only an observation, never spoken words, audio, screenshots of
transcripts, device labels, or account details. This message is enough:

```text
Physical check: MacBook or Big Mac | input correct: yes/no | headset output: yes/no | draft before pause: yes/no | final review/discard: yes/no | echo setting: On/Off/Not reported | unexpected echo or self-hearing: yes/no | Interrupt button: yes/no | spoken interrupt: yes/no/not tried | mic off after End: yes/no
```

## Optional metadata only

After End, open **Audio, conversation and privacy settings → Call diagnostics
(no conversation content) → Download timing report**. Keep the file private.
In the existing checkout, the optional summary reads that file locally and
does not talk to the app or start any test:

```sh
python3 -m scripts.voice_hardware_smoke "$HOME/Downloads/dex-vox-timing.json"
```

Use the actual fresh download path if Brave gave it a different name or
location. The summary validates the closed v2 app format and reports counts
of completed replies, timed replies, interruptions and failures. When every
completed reply was timed, it also reports the browser output-clock median
after five samples and the 95th percentile after twenty. Otherwise those
estimates are omitted. These are browser estimates, not acoustic measurements
or proof that the headset played. Success
means **the metadata is valid**, not that any device, caption, echo,
interruption or latency check passed. No hardware gate is changed or passed.
If no replies were sent or there is no report, the manual observation above
is still the right result.
