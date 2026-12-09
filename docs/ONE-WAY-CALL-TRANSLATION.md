# Send a reviewed Spanish phrase to a call

Dex Vox can send one edited English-to-Spanish translation to a separately chosen **BlackHole 2ch** output. It does not join a meeting, capture other participants, route their audio back, change macOS defaults, or translate continuously. The receiving app can independently use the BlackHole input as its microphone. You must tell participants when you’re using a synthesized translation.

## Test while no one else can hear

1. In Dex Vox **Live Talk → Audio settings**, select a named physical microphone and named headphones. Do not choose **System default**, BlackHole, an aggregate device, or a multi-output device for either role.
2. In the meeting app’s audio settings, select **BlackHole 2ch** for the microphone and your **physical headphones** for the speaker. Do not send meeting playback into BlackHole; it would feed back to the microphone. Do not change your Mac’s default audio devices. Keep the actual meeting muted while setting up.
3. In Dex Vox, choose **Translate spoken turn → English to Spanish**, confirm an approved Spanish output voice, record a short English phrase, and review both the recognized text and the translation.
4. Render the phrase and use **Play translation** to hear it privately in your headphones. Separately choose **BlackHole 2ch** in the call-send controls, confirm the route, and use **Send this phrase**. Verify it in the meeting app’s microphone test first. Nothing is sent merely by recording, rendering, or previewing.
5. To stop, close the translation dialog or use its Stop control. Before switching back to normal conversation, mute the call and restore its physical microphone. Dex Vox cannot verify another app’s routing, mute setting, or receipt.

The pilot recognizes a narrow set of named physical devices such as the built-in MacBook microphone and External Headphones. These are the identities the browser reports, not a hardware attestation. A browser may not expose an exact permitted output. If the route cannot be verified, the Send control stays unavailable or refuses without playing to another device. You can still use the normal reviewed translation workflow on a suitable private output.

## Acceptance boundary

Local browser fixtures verify the separate preview/send controls with synthetic capture and exact mocked sinks, not a physical call or actual sound reaching another listener. A real English-to-Spanish rehearsal on the specific MacBook, Brave/Zoom configuration, approved voice, and physical headphones remains required. No fixture result passes two-way interpretation or echo acceptance.

Sources: [BlackHole’s virtual microphone guide](https://github.com/ExistentialAudio/BlackHole/wiki/Use-BlackHole-as-a-Virtual-Microphone), [Zoom desktop audio settings](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0060612), [Zoom Web App audio settings](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0059423), and the [W3C Audio Output Devices API](https://www.w3.org/TR/audio-output/).
