# Raga

Turn a song recording into a guitar accompaniment you can listen to, follow, and practice.

Studio is a local browser app with a personal song library. Import a recording, choose an arrangement model, and generate one guitar part. Play the original and guitar together, follow the timed frets or tablature, loop a passage, and return to saved versions.

**Experimental prototype.** Arrangements can get the harmony, timing, or fingering wrong. Raga aims to make a useful accompaniment; it does not guarantee an exact transcription of the original guitar performance.

**Local-first storage, cloud generation.** Your library and player run on your computer. Real generation sends audio to Modal and model providers through OpenRouter and can incur model and compute charges. You can try the isolated demo without accounts or generation charges.

https://github.com/user-attachments/assets/3b215bdf-43dd-46ea-8445-dbf2e96270f3

Live arrangement of [“Georgia” by HoliznaCC0](https://freemusicarchive.org/music/holiznacc0/music-from-the-vault/georgia/) ([CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)) with Astra Low. This 59-second walkthrough condenses the generation wait. The isolated demo below uses synthetic music and simulated generation.

## Transcription results

**With Python, a general-purpose model came within 3.85 F1 points of a guitar transcription specialist.** On 145 held-out electric guitar clips, Astra scored **81.71** for note transcription, compared with **85.56** for [Riley GAPS](https://arxiv.org/abs/2408.08653). Given the same audio and turn limit without Python, Astra scored **6.44**.

We ran 1,128 Astra trials across 188 ten-second clips, testing both modes at three budgets. The chart shows the highest budget and compares each method on the same recordings.

![Held-out scores. On notes, Astra with Python trailed Riley GAPS and Riley FL and outscored Basic Pitch. On 30 core chord clips it scored 76.07 for labels and 65.62 for changes within 100 ms.](docs/assets/transcription-comparison.svg)

Chord results are exploratory. Astra with Python averaged 8.23 points above BTC on chord labels, but the 95% confidence interval ranged from −2.24 to +18.69 points. These tests measure short-clip transcription. Full-song arrangement quality and playability still need separate evaluation.

[Full-size comparison](docs/assets/transcription-comparison.svg) · [Budget effects](docs/assets/transcription-budget.svg) · [All test scores by method and budget (CSV)](docs/assets/transcription-scores.csv)

<details>
<summary>How often did Astra finish, and how did we score the trials?</summary>

Astra with Python completed 129 of 145 note clips at the lowest budget and 142 at the highest. Mean note F1 rose 7.71 points overall. On the 128 clips it completed at both budgets, the gain was only 0.82 points.

![Note F1 at 4, 8 and 16 turns was 74.00, 81.27 and 81.71. On clips completed at both extremes, the 95% confidence interval for the gain was −0.25 to +1.88 points.](docs/assets/transcription-budget.svg)

- **Test set.** We used one ten-second clip per recording family. EGDB supplied 145 electric guitar clips from one performer. IDMT-SMT-GUITAR supplied 30 core acoustic guitar clips and 13 additional clips with uncertain labels masked. The CSV reports the latter separately. Training overlap is unknown.
- **Methods.** Both modes used `openai/gpt-6.3-astra` with audio input and low reasoning effort. Only one could execute Python. The three budgets allowed 4, 8 or 16 turns, 4,000, 8,000 or 16,000 output tokens, and 75, 150 or 300 seconds. Each task used the same audio and references across methods. We also ran [specialist models](evals/baselines/setup/manifest.json) and a fixed signal processing program on the same clips.
- **Scoring.** [Note F1](evals/scorers/notes.py) matches pitch within 50 cents and onset within 50 ms, ignoring end time. [Chord accuracy](evals/scorers/chords.py) measures major/minor agreement over eligible time, including no-chord regions. Change F1 scores timing separately. Each clip has equal weight. Confidence intervals use paired differences across recording families.
- **Accounting.** Of 1,128 original Astra attempts, 1,104 completed and 24 failed. Failures scored zero. All 709 local comparisons completed. We excluded retries. The CSV omits undefined timing scores from the corresponding means and reports each denominator.

</details>

## How it works

Raga keeps the [arranging loop](runner/arranger.py) small: give an audio-capable model a Python studio, let it hear its own work, and let it revise the guitar part.

```mermaid
flowchart LR
    subgraph Local["Your computer"]
        Song["Import a recording"] --> Loop["Small arranging loop"]
        Loop -->|Submitted events| Render["Validate, render and save"]
        Render --> Player["Practice player"]
    end
    subgraph Cloud["Cloud generation"]
        Model["Audio model<br/>OpenRouter"]
        Studio["Python studio<br/>Modal"]
    end
    Loop -->|Task, feedback and audio clips| Model
    Model -->|Python code| Loop
    Loop -->|Code and prepared recording| Studio
    Studio -->|Results and requested previews| Loop
```

- **Let the model choose the method.** It writes Python to analyze the recording, explore harmony and timing, and synthesize candidate guitar parts. The harness supplies execution, `listen(...)` and `submit(...)`; it does not prescribe a chord-recognition pipeline.
- **Listen, revise, repeat.** Variables and files persist between turns. The next turn receives diagnostics, errors and any requested source, guitar or mixed audio excerpt. The model can revise its code and arrangement within the session before submitting a part, within action and runtime limits.
- **Save an explicit guitar part.** The model submits timed guitar events, capo, playing instructions and bar timing. Raga checks the submission and renders the saved events into guitar audio for the player. Musical quality still needs a listening and playing review.

## Try Studio

Run from a source checkout on macOS or Linux. Windows is not currently supported. The project uses Unix-specific worker and filesystem operations; CI runs on Ubuntu.

Install these prerequisites:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) **0.14.0 or newer**. uv installs the Python **3.15.3** interpreter pinned in `.python-version` when needed.
- [Node.js and npm](https://nodejs.org/en/download). Use an active LTS release; the pinned Next.js package requires Node **20.9.0 or newer**.
- [FFmpeg](https://ffmpeg.org/download.html) on `PATH` for MP3 imports and WAV conversion. The bundled demo recordings do not need it.

```sh
git clone https://github.com/aaronabraham311/raga.git
cd raga
uv sync --locked
npm ci --prefix client
npm --prefix client run build
uv run --locked python -m studio demo
```

Open **[http://127.0.0.1:8135](http://127.0.0.1:8135)**. Confirm the **Demo environment** banner, open a sample song, and press Play. Try the Source and Guitar levels, looping, playback speed, and the Chords, Tab, and Live views. Chord labels appear when the saved part includes them.

The demo uses synthetic recordings and simulated model responses with the local worker, renderer, library, and player. Generating another version demonstrates the workflow, not a model's musical ability. It uses a temporary library, removed when you stop the server with **Ctrl+C**.

If the build reports a Turbopack worker/process error in a restricted environment, try `npm --prefix client run build -- --webpack`, then run the demo command again. A “Build Studio first” error means `client/out` is missing; build the client from this checkout.

Dependency installation needs network access. After setup, the demo needs no model credentials or remote generation services. uv creates `.venv`; move an existing environment outside the checkout before syncing if you need to preserve it.

## Use your own library

Stop the demo, then run:

```sh
uv run --locked python -m studio
```

Open **[http://127.0.0.1:8000](http://127.0.0.1:8000)**. Import a WAV or MP3 recording to create a song. Imports accept up to **15 minutes** and **256 MiB**; start with a short clip while assessing arrangement quality. Importing a recording alone does not generate a part.

Your personal library persists in `~/.raga`, including recordings, saved versions, and job records. Set `RAGA_DATA_DIR` to choose a directory outside any Git checkout. The demo uses a separate library and does not populate your personal one.

Saved arrangements offer synchronized source/guitar playback, passage loops, slower playback, and version selection. Export the guitar audio, source audio, performance JSON, or a Guitar Pro file. Guitar Pro rhythm notation is approximate; performance JSON preserves the timed events. Downloaded exports remain separate from library deletions.

Without model credentials, you can import recordings and use existing saved arrangements. If `OPENROUTER_API_KEY` is already set, startup also fetches the model catalog and enables compatible generation choices. An arrangement starts only when you submit a job.

## Generate an arrangement

Real generation needs an [OpenRouter](https://openrouter.ai/) API key and a [Modal](https://modal.com/docs/guide/getting-started) account with credentials. Use recordings you are entitled to process with those services.

Configure Modal using its [token setup](https://modal.com/docs/cli/latest/token#modal-token-new), or export `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` in your shell. Export `OPENROUTER_API_KEY` as well. [`.env.example`](.env.example) lists configuration names; Raga does not automatically load a `.env` file. Keep credentials outside versioned files.

Stop Studio with **Ctrl+C**, then restart it with one arrangement model enabled. Replace `MODEL_ID` with a compatible OpenRouter model ID:

```sh
uv run --locked python -m studio start --model MODEL_ID
```

Open your song, choose **New arrangement**, review the model and remote-processing notice, and submit. Studio checks the selected model's current audio-input, text-output, routing, and price compatibility before generation. An arbitrary OpenRouter model may not support the required workflow.

The processing boundary is:

| Operation                                                                        | Where it happens                                                |
| -------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| Import, audio preparation, library storage, playback, and final guitar rendering | Your computer                                                   |
| Run model-written Python against the prepared recording                          | A Modal sandbox; the prepared recording is uploaded             |
| Interpret requested audio clips and produce arrangement steps                    | OpenRouter and the selected model provider                      |
| Summarize progress, when enabled                                                 | A separate lightweight model receives text from completed steps |

The browser generation flow has **no preset spending cap**. Model, progress-summary, and sandbox charges depend on usage. Recorded model cost is not an all-inclusive compute bill, and cancelling a job does not undo charges for in-flight work. Review usage with both services.

You can cancel jobs, inspect their status, and keep using saved versions while a new one runs. An interrupted job is not automatically rerun; check any unknown billing or unconfirmed sandbox cleanup before explicitly starting another attempt.

## Current limits

- Musical quality varies by recording and model. Harmony, timing, and physical playability need separate review; a successful render does not establish any of them.
- The application handles one song, one selected arrangement model, and one guitar part per job. Full ensemble transcription and experiment/model comparison batches are outside the Studio workflow.
- Tablature and optional chord labels describe the generated part. They do not establish note-for-note fidelity to the source.
- Studio binds to `127.0.0.1` for personal use. It is not a hosted, multi-user service.
- The synthetic demo demonstrates application behavior. It is not an accuracy benchmark or evidence of live provider reliability.

## Development

Run the repository checks from the root:

```sh
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked python scripts/check_python_conventions.py
uv run --locked pytest -q
```

FFmpeg is required for the audio-conversion checks. The Python suite covers the application, engine, storage, and experiments; offline tests substitute external services. Type checking excludes historical experiments and specialist baseline workers, as configured in `pyproject.toml`.

For the browser checks, install the Playwright browser once, then run the suite:

```sh
cd client
npx playwright install chromium
npm run check
npm run test:e2e
```

On Linux, Playwright may also need [system browser dependencies](https://playwright.dev/docs/browsers#install-system-dependencies). The browser suite builds the app and uses isolated copies of the demo library. It does not submit paid generation jobs. In a restricted build environment, build with `npm run build -- --webpack` and run `npx playwright test` instead.

For bug reports, include the commit, OS, Python/Node versions, command or action, expected behavior, and observed result. Remove keys, private recordings, and sensitive job output before sharing. [Issues](https://github.com/aaronabraham311/raga/issues) and small, focused pull requests are useful ways to help. Agent workflows and project conventions are in [`AGENTS.md`](AGENTS.md) and [`skills/`](skills/).

See [Contributing](CONTRIBUTING.md) for the contribution workflow and the [security policy](SECURITY.md) for reporting suspected vulnerabilities privately.

## Repository map

| Directory                                                         | Purpose                                                                    |
| ----------------------------------------------------------------- | -------------------------------------------------------------------------- |
| [`studio/`](studio/)                                              | Local API, persistent library, migrations, and generation worker           |
| [`client/`](client/)                                              | Browser library, job views, and practice player                            |
| [`runner/`](runner/)                                              | Arrangement engine, provider requests, sandbox tools, and guitar rendering |
| [`evals/`](evals/)                                                | Research, datasets, scoring, and experiment workflows                      |
| [`tests/`](tests/)                                                | Python regressions and fixtures; browser tests live in `client/e2e/`       |
| [`experiments/audio-guitar/`](experiments/audio-guitar/README.md) | Historical chord baseline and song-arrangement experiments                 |

Local recordings, model weights, private traces, and generated media are excluded by [`.gitignore`](.gitignore). Ignoring a path does not remove previously tracked content or Git history; inspect the staged diff before contributing.

## License

Raga's original source code is licensed under the [MIT License](LICENSE).

Third-party code, fonts, and other assets retain their respective licenses; see [third-party notices](THIRD_PARTY_NOTICES.md). The browser build includes the applicable license texts under `licenses/` and `notation/`. Raga's source-code license does not grant rights to third-party recordings, compositions, arrangements, datasets, or model weights. External service terms apply separately.

Publication review of musical material in Git history and historical PR attachments is still pending.
