import argparse
import contextlib
import json
import sys
import time
from pathlib import Path


class BTC:
    def __init__(self):
        import numpy as np
        import torch
        from btc_model import BTC_model
        from utils.hparams import HParams
        from utils.mir_eval_modules import audio_file_to_features, idx2chord

        torch.set_num_threads(1)
        self.config = HParams.load("run_config.yaml")
        self.features = audio_file_to_features
        self.labels = idx2chord
        self.model = BTC_model(config=self.config.model).cpu().eval()
        with torch.serialization.safe_globals(
            [
                np.core.multiarray.scalar,
                np.dtype,
                type(np.dtype("float32")),
                type(np.dtype("float64")),
            ]
        ):
            checkpoint = torch.load(
                "test/btc_model.pt", map_location="cpu", weights_only=True
            )
        self.mean, self.std = checkpoint["mean"], checkpoint["std"]
        self.model.load_state_dict(checkpoint["model"])

    def predict(self, audio):
        import numpy as np
        import torch

        started = time.monotonic()
        feature, time_unit, _ = self.features(audio, self.config)
        feature = (feature.T - self.mean) / self.std
        steps = self.config.model["timestep"]
        padding = steps - (len(feature) % steps)
        feature = np.pad(feature, ((0, padding), (0, 0)), mode="constant")
        values = torch.tensor(feature, dtype=torch.float32).unsqueeze(0)
        prepared = time.monotonic()
        states = []
        with torch.no_grad():
            for index in range(len(feature) // steps):
                attended, _ = self.model.self_attn_layers(
                    values[:, index * steps : (index + 1) * steps]
                )
                prediction, _ = self.model.output_layer(attended)
                states.extend(prediction.reshape(-1).tolist())
        finished = time.monotonic()
        states = states[:-padding]
        starts = [0] + [i for i in range(1, len(states)) if states[i] != states[i - 1]]
        ends = starts[1:] + [len(states)]
        lab = "".join(
            f"{start * time_unit:.3f} {end * time_unit:.3f} {self.labels[states[start]]}\n"
            for start, end in zip(starts, ends, strict=True)
        )
        return lab, prepared - started, finished - prepared


class ChordFormer:
    def __init__(self):
        import torch
        from confor_head16 import ChordNet
        from extractors.cqt import CQTV2
        from extractors.xhmm_ismir import XHMMDecoder
        from mir import DataEntry, io
        from mir.nn.train import NetworkInterface
        from settings import DEFAULT_HOP_LENGTH, DEFAULT_SR

        torch.set_num_threads(1)
        self.networks = []
        for i in range(5):
            name = f"chordformer_head16(1.0,1.0)_s{i}.best"
            checkpoint = Path("cache_data") / (name + ".sdict")
            if not checkpoint.is_file():
                raise FileNotFoundError(str(checkpoint))
            network = NetworkInterface(ChordNet(None), name, load_checkpoint=False)
            if not network.finalized:
                raise ValueError("published checkpoint was not loaded")
            self.networks.append(network)
        self.decoder = XHMMDecoder(template_file="data/submission_chord_list.txt")
        self.entry_type, self.music_io, self.cqt = DataEntry, io.MusicIO, CQTV2
        self.sr, self.hop = DEFAULT_SR, DEFAULT_HOP_LENGTH

    def predict(self, audio):
        import numpy as np

        started = time.monotonic()
        entry = self.entry_type()
        entry.prop.set("sr", self.sr)
        entry.prop.set("hop_length", self.hop)
        entry.append_file(audio, self.music_io, "music")
        entry.append_extractor(self.cqt, "cqt")
        features = entry.cqt
        prepared = time.monotonic()
        probabilities = [network.inference(features) for network in self.networks]
        probabilities = [
            np.mean([p[i] for p in probabilities], axis=0)
            for i in range(len(probabilities[0]))
        ]
        chordlab = self.decoder.decode_to_chordlab(entry, probabilities, False)
        finished = time.monotonic()
        lab = "".join(f"{row[0]:.12f} {row[1]:.12f} {row[2]}\n" for row in chordlab)
        return lab, prepared - started, finished - prepared


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("btc", "chordformer"))
    args = parser.parse_args()
    sys.path.insert(0, str(Path.cwd()))
    model = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                initialized = time.monotonic()
                initialization_s = 0.0
                if model is None:
                    model = BTC() if args.kind == "btc" else ChordFormer()
                    initialization_s = time.monotonic() - initialized
                lab, preprocessing_s, inference_s = model.predict(request["audio"])
            result = dict(
                lab=lab,
                initialization_s=initialization_s,
                preprocessing_s=preprocessing_s,
                inference_s=inference_s,
            )
        except Exception as exc:
            result = dict(error=str(exc) or type(exc).__name__)
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
