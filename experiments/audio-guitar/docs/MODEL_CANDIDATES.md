# Next recognizer shortlist

Primary project sources inspected during day-two wrap-up. No model installed,
downloaded or executed, and no local compatibility or accuracy established.
Order below is an assistant recommendation, not a measured ranking.

1. **BTC (Bi-directional Transformer for Chord Recognition)**: first proposed
   neural baseline. Authors' PyTorch implementation supports major/minor and
   larger vocabularies with timestamped lab-file output. Start with major/minor
   for vocabulary comparability. Useful learning connection: sequence context
   learned through attention rather than our hand-set switch penalty. README
   lists older dependency minima; inspect inference code/checkpoint availability,
   exact checkpoint terms and modern local compatibility before installation.
   Repository is MIT licensed; this alone does not establish separate checkpoint
   terms. No claim that BTC is currently best or will fix these clips.
2. **madmom CNN + CRF**: backup learned baseline. CNNChordFeatureProcessor learns
   audio features; CRFChordRecognitionProcessor decodes timed major/minor labels.
   Documentation supplies models and examples. Source is BSD; models/data are
   generally CC BY-NC-SA 4.0 unless otherwise stated. This matters for any later
   commercial product. Local build/runtime compatibility remains untested.
3. **Chordino / NNLS Chroma**: optional diagnostic fallback, not an additional
   neural experiment by default. Uses harmonic-note decomposition, bass/treble
   chroma, chord profiles and temporal decoding. Official page calls the decoder
   simple/non-state-of-the-art. Published Mac binary is described as Intel;
   native Apple Silicon packaging/build remains unverified.

Limit next session to one runnable candidate, at most two if necessary. Preserve
native timestamps, adapt labels explicitly, and compare the same two crops on
the nine partial timing constraints plus D/Am accompaniment references separately.
Do not add our smoothing on top before measuring each published pipeline as-is.
Reviewed passages are development data; a new song is still needed for a later
independent comparison. No training or paid compute needed for the proposed test.

## Primary sources

- BTC authors' code, requirements and inference: https://github.com/jayg996/BTC-ISMIR19
- BTC paper: https://arxiv.org/abs/1907.02698
- madmom CNN/CRF API: https://madmom.readthedocs.io/en/v0.16/modules/features/chords.html
- madmom requirements and separate model/code licenses: https://github.com/CPJKU/madmom
- Chordino authors' description: https://isophonics.net/nnls-chroma
