# Send a reviewed Spanish phrase to a call

Dex Vox can send one edited English-to-Spanish translation to a separately chosen **BlackHole 2ch** output. It does not join a meeting or change macOS defaults. The separate receive mode below can translate one explicitly authorized Spanish phrase to English; neither mode translates continuously. The receiving app can independently use the BlackHole input as its microphone. You must tell participants when you’re using a synthesized translation.

## Test while no one else can hear

Keep Dex Vox and Zoom in separate windows that are visible side by side.
Start with the Zoom desktop app. For Zoom Web, use a separate Brave window,
not a neighboring tab: hiding the Dex Vox tab closes the translation dialog,
discards the current phrase, and clears call-input approval. Switching tabs
is not an audio-device failure. On return, Live Talk explains why the turn
closed. Open translation again and confirm the route before starting a
new turn. Closing the dialog cannot undo audio already sent to the call.

1. In Dex Vox **Live Talk → Audio settings**, select a named physical microphone and named headphones. Do not choose **System default**, BlackHole, an aggregate device, or a multi-output device for either role.
2. In the meeting app’s audio settings, select **BlackHole 2ch** for the microphone and your **physical headphones** for the speaker. Do not send meeting playback into BlackHole; it would feed back to the microphone. Do not change your Mac’s default audio devices. Keep the actual meeting muted while setting up.
3. In Dex Vox, choose **Translate spoken turn → English to Spanish**, confirm an approved Spanish output voice, record a short English phrase, and review both the recognized text and the translation.
4. Render the phrase and use **Play translation** to hear it privately in your headphones. Separately choose **BlackHole 2ch** in the call-send controls, confirm the route, and use **Send this phrase**. Verify it in the meeting app’s microphone test first. Nothing is sent merely by recording, rendering, or previewing.
5. To stop, close the translation dialog or use its Stop control. Before switching back to normal conversation, mute the call and restore its physical microphone. Dex Vox cannot verify another app’s routing, mute setting, or receipt.

The pilot recognizes a narrow set of named physical devices such as the built-in MacBook microphone and External Headphones. These are the identities the browser reports, not a hardware attestation. A browser may not expose an exact permitted output. If the route cannot be verified, the Send control stays unavailable or refuses without playing to another device. You can still use the normal reviewed translation workflow on a suitable private output.

## Listen privately to a reviewed phrase from the call

- Switch the call app’s **speaker** to **BlackHole 2ch**, and keep its **microphone** physical or muted. That is the opposite of the outbound setup. One shared bus must not do both jobs. While the call uses BlackHole as its speaker, the original call is not automatically mirrored to your headphones; Dex Vox only plays the translation you approve.
- In Dex Vox, select **Spanish to English**, choose named physical headphones in **Audio settings**, and use **Translate one phrase from a call**. Select the exact BlackHole input yourself and confirm everyone whose audio may be captured agrees. No recording starts on setup.
- With the call participants’ agreement, press **Record** for the specific short phrase, stop recording, choose **Transcribe**, and review. Render and play the English translation through your physical headphones. It is never sent back into the call by this mode.
- Leave or stop the capture dialog to revoke the input. Switch the call app’s speaker back to your headphones to hear the meeting normally. The app cannot confirm which other application is feeding BlackHole or that anyone has consented.

If audio devices change while the microphone is opening or recording, check
the route and start a fresh turn. Dex Vox discards the interrupted recording
rather than guessing which device captured it.

## Acceptance boundary

Local browser fixtures verify the separate preview/send controls with synthetic capture and exact mocked sinks, not a physical call or actual sound reaching another listener. A real English-to-Spanish rehearsal on the specific MacBook, Brave/Zoom configuration, approved voice, and physical headphones remains required. A separate physical rehearsal is needed for the return direction. No fixture result passes simultaneous interpretation, actual participant consent, or echo acceptance.

Sources: [BlackHole’s virtual microphone guide](https://github.com/ExistentialAudio/BlackHole/wiki/Use-BlackHole-as-a-Virtual-Microphone), [Zoom desktop audio settings](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0060612), [Zoom Web App audio settings](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0059423), and the [W3C Audio Output Devices API](https://www.w3.org/TR/audio-output/).
