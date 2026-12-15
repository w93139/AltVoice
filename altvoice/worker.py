"""Runs in the separate, user-installed YingMusic environment on Apple Silicon."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace


def convert(engine, shared, source, reference, work):
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        PYTORCH_ENABLE_MPS_FALLBACK="1",
        GRADIO_ANALYTICS_ENABLED="False",
    )
    sys.path.insert(0, str(engine))
    import my_inference as svc
    import torch
    import yaml

    if not torch.backends.mps.is_available():
        raise RuntimeError("Apple MPS unavailable")
    device = torch.device("mps")
    model_paths = {
        "rmvpe.pt": shared / "rmvpe/rmvpe.pt",
        "campplus_cn_common.bin": shared / "campplus/campplus_cn_common.bin",
    }
    svc.load_custom_model_from_hf = lambda repo, name, *a, **kw: str(model_paths[name])
    config = yaml.safe_load((engine / "configs/YingMusic-SVC.yml").read_text())
    config["model_params"]["vocoder"]["name"] = str(shared / "bigvgan")
    config["model_params"]["speech_tokenizer"]["name"] = str(shared / "whisper")
    local = work / "inference.yml"
    local.write_text(yaml.safe_dump(config))
    args = SimpleNamespace(
        config=str(local),
        checkpoint=str(engine / "models/YingMusic-SVC-full.pt"),
        source=str(source),
        target=str(reference),
        output=str(work),
        expname="voice",
        fp16=True,
        f0_condition=True,
        semi_tone_shift=0,
        length_adjust=1.0,
        inference_cfg_rate=0.7,
        diffusion_steps=30,
    )
    with torch.inference_mode():
        bundle = list(svc.load_models_api(args, device))
        # RMVPE can return float64. Cast before upstream moves it to MPS.
        pitch = bundle[2]
        bundle[2] = lambda *a, **kw: pitch(*a, **kw).astype("float32", copy=False)
        path = Path(svc.run_inference(args, bundle, device))
        torch.mps.synchronize()
    path.replace(work / "converted.wav")


if __name__ == "__main__":
    convert(*[Path(arg).resolve() for arg in sys.argv[1:]])
