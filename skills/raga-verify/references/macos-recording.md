# Record a Studio walkthrough on macOS

Use this procedure for agent-operated video proof. Keep recorder helpers and media outside the repository. Operate the app with the available computer/browser tools; capture runs alongside those actions. A scripted test replay is not the implementation agent's walkthrough.

## Prepare once, then reuse

1. Build the current checkout and launch `uv run --locked python -m studio demo` following [the demo setup instructions](../SKILL.md#start-the-offline-studio-demo). Open `http://127.0.0.1:8135` and confirm the **Demo environment** banner. Use a dedicated retained demo directory for restart checks; never seed or reset Aaron's personal library. Record the tested commit. Choose a short sequence showing the changed behavior and one relevant failure/recovery or interaction transition. Aim for 30–60 seconds when that covers the claim; a full generation flow can require more.
2. Prefer an existing, inspected ScreenCaptureKit helper. On this machine, the recorder used successfully on December 23, 2026 is `/private/tmp/raga-pitch-capture/record`, with source at `/private/tmp/raga-pitch-capture/record.swift`. These are disposable caches: check that they exist and inspect the source before executing. Do not assume another chat has this conversation or that `/private/tmp` survives cleanup.
3. Confirm the exact native Chrome window and visible tab before starting. A browser-tool tab action can operate a background tab. Bring the target tab into the recorded window and inspect a native screenshot. The cached recorder selects the first Chrome window titled `Raga Studio`; if more than one matches, adapt a temporary copy to select the observed window ID explicitly. Never guess a window ID or publish other tabs, bookmarks, notifications or private material.
4. Capture a two-second rehearsal into a fresh private directory. Check that a nonempty video is finalized, framing is correct, and audio is present when relevant. Include a brief synthetic playback passage to check for silence. Preserve the user's system volume and mute state. A model's inability to receive audio input does not mean ScreenCaptureKit cannot capture it; distinguish captured audio, measured non-silence and direct listening.

If the cached binary is missing but its inspected source remains, compile a temporary copy with `xcrun swiftc`, using a temporary `-module-cache-path`. If both are missing, create a temporary native helper using this API recipe:

- Obtain windows with `SCShareableContent.excludingDesktopWindows`; select the observed `SCWindow` by ID and verify its owning application.
- Use `SCContentFilter(desktopIndependentWindow:)` and `SCStreamConfiguration` with the window dimensions, cursor capture, a bounded frame rate, `capturesAudio = true`, and stereo audio.
- Add screen and audio outputs on one serial sample queue. Write H.264 video and AAC audio to an MP4 with `AVAssetWriter`; begin its session at the first valid video sample's presentation timestamp and retain original timestamps.
- Bound the recording duration and provide an early stop signal. Stop the stream, drain the sample queue, finish both writer inputs and await finalization. Report a stream/writer error instead of treating file existence as success.

Do not start with QuickTime, an OS-wide recording, new browser tests or a new repository recorder. If screen-capture permission is missing, resolve or report that specific permission issue; switching recorders does not establish permission. Follow the active tool's approval rules.

## Capture and inspect

The inspected cached recorder accepts `OUTPUT_MP4 MAX_SECONDS`. It stops early when `OUTPUT_MP4.stop` exists, so choose a fresh output path for every attempt:

```sh
/private/tmp/raga-pitch-capture/record /private/tmp/raga-proof-UNIQUE/raw.mp4 90
```

Create that fresh directory first. Wait for `FIRST_FRAME` and `CAPTURING` before operating the app. Use a yielded command session; do not block conversation for the whole recording. Execute the rehearsed interactions, then create the stop file and wait for successful writer finalization. Keep the uncut original, including failed attempts that revealed a defect.

Use an installed, inspected FFmpeg binary to crop out browser chrome when needed and prepare a shareable H.264/AAC MP4. The prior binary cache is `/private/tmp/raga-media-tools/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v9.0`; check availability before relying on it. Derive the crop from this capture's actual frame, not an old window size. Copy the audio stream when only cropping the picture. Review the resulting frames, duration and soundtrack; do not mistake a successful encode for correct footage. Label any time cuts or speed changes. If direct listening is unavailable, state that limit and inspect the audio track/levels without claiming to have heard it.

## Attach without rediscovering the upload path

1. Open the PR description editor. Try the browser tool's documented file-chooser flow once, using the inspected shareable MP4. If it fails with an unavailable backend node or file access error, use the native fallback instead of repeatedly invoking the same chooser or changing extension permissions unnecessarily.
2. Native fallback verified here: open the MP4's location in Finder, select the file, copy it, focus the PR description textarea and paste. GitHub inserts an uploading placeholder, then replaces it with the attachment URL. Copy the file itself, not its pathname as text. This is an attachment upload; follow the active tool's authorization rules.
3. Preserve the PR's substantive description while updating evidence and limits. Put the resulting `https://github.com/user-attachments/assets/...` URL in its own paragraph, with the tested commit and fixture/live boundary nearby. Save and reload the PR: its client-side editor preview can show a plain link until reload.
4. Play the saved embedded video and observe the time advancing. Enable the video's audio control when relevant while preserving system volume/mute; pause it when finished. Verify success from the actual hosted player, not just the attachment URL. Mark the playback checklist only after this check succeeds.

## Known working evidence

[PR #41](https://github.com/aaronabraham311/raga/pull/41) contains the [46-second drag-to-loop walkthrough](https://github.com/user-attachments/assets/98099719-d583-43f0-821c-011501e15439), captured from the real Chrome player at `7528945` with synthetic music. ScreenCaptureKit captured video and non-silent audio; the saved GitHub player was observed advancing with its audio track enabled. Direct listening by the model was unavailable. The first recording exposed a keyboard-to-pointer focus defect, which was corrected and manually rechecked before the final capture. This is evidence for that capture and revision, not a guarantee about another machine, current permissions or musical quality.
