"""股市框的短期走勢預測（Chronos），由 jarvis/stocks.py 以子程序呼叫，用獨立的 .venv-chronos。

stdin：{"series": {"代號": [收盤價, ...]}, "horizon": 10}
stdout：{"model": "...", "forecast": {"代號": {"q10": [...], "q50": [...], "q90": [...]}}}
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("HF_HOME", str(ROOT / "models" / "hf"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import torch  # noqa: E402
from chronos import BaseChronosPipeline  # noqa: E402

torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) // 2)))
MODELS = ["amazon/chronos-2", "amazon/chronos-bolt-small"]


def main() -> None:
    req = json.load(sys.stdin)
    horizon = int(req.get("horizon", 10))
    names = [k for k, v in req["series"].items() if len(v) >= 30]
    err = None
    for model in MODELS:
        try:
            t = time.time()
            pipe = BaseChronosPipeline.from_pretrained(model, device_map="cpu")
            ctx = [torch.tensor(req["series"][k][-512:], dtype=torch.float32) for k in names]
            q, _ = pipe.predict_quantiles(ctx, prediction_length=horizon, quantile_levels=[0.1, 0.5, 0.9])
            out = {}
            for i, k in enumerate(names):
                a = q[i].squeeze().tolist() if hasattr(q[i], "tolist") else q[i]
                if a and isinstance(a[0], list) and len(a) == horizon:
                    out[k] = {"q10": [r[0] for r in a], "q50": [r[1] for r in a], "q90": [r[2] for r in a]}
            json.dump({"model": model.split("/")[-1], "forecast": out, "sec": round(time.time() - t, 1)}, sys.stdout)
            return
        except Exception as e:  # noqa: BLE001
            err = f"{model}: {e}"
    json.dump({"error": err or "no series"}, sys.stdout)


if __name__ == "__main__":
    main()
