"""Model call: one <=3B open model via mlx-lm, greedy (temperature 0), seeded, loaded once per process.

Model choice: env DESHMI_MODEL = minicpm (openbmb/MiniCPM5-2B, default) | qwen (Qwen/Qwen3.5-2B) | granite (ibm-granite/granite-4.1-3b) |
apertus | north; or env DESHMI_MODEL_ID = any HF repo id (wins over DESHMI_MODEL). The >3B refusal applies to all.
Stub: env DESHMI_STUB=1 (or set_stub(True)) returns a fixed text with no model, for tests.
Backend: env DESHMI_BACKEND = mlx (Apple) | cuda (vLLM, Linux + NVIDIA) | hf; unset = mlx on macOS, cuda with a GPU, else hf (transformers greedy, any torch
device). Every backend decodes greedily with the same seed, prompts and chat template; budget counting is identical.
"""
from __future__ import annotations

import os

from .budget import Budget

MODELS = {
    "qwen": "Qwen/Qwen3.5-2B",
    "granite": "ibm-granite/granite-4.1-3b",
    "minicpm": "openbmb/MiniCPM5-2B",
    "apertus": "swiss-ai/Apertus-v1.1-1.5B-Instruct",
    "north": "mlx-community/North-Micro-Vision-Instruct-bf16",
}
# Pinned Hub commits for the default models (the entry uses minicpm at this commit). A DESHMI_MODEL_ID
# override is not pinned.
REVISIONS = {
    "openbmb/MiniCPM5-2B": "42433e90dad95123ab87729fd7011e7110629556",
}
MAX_PARAMS = 3_000_000_000
_PATTERNS = ["*.json", "*.safetensors", "*.txt", "*.jinja", "tokenizer*", "*.model"]

_STATE: dict = {"stub": os.environ.get("DESHMI_STUB") == "1", "model": None, "tok": None, "name": None,
                "params": None}


BACKENDS = ("mlx", "cuda", "hf")


def default_backend() -> str:
    """mlx on macOS, cuda on Linux with an NVIDIA GPU, else hf (a lab run without DESHMI_BACKEND crashed on mlx, L9)."""
    import platform
    import shutil
    if platform.system() == "Darwin":
        return "mlx"
    if shutil.which("nvidia-smi") or os.path.exists("/dev/nvidia0"):
        return "cuda"
    return "hf"


def backend() -> str:
    b = (os.environ.get("DESHMI_BACKEND") or default_backend()).strip().lower()
    if b not in BACKENDS:
        raise ValueError(f"DESHMI_BACKEND={b!r}; use one of {BACKENDS}")
    return b


def set_stub(on: bool) -> None:
    _STATE["stub"] = bool(on)


def model_name() -> str:
    return os.environ.get("DESHMI_MODEL_ID") or MODELS[os.environ.get("DESHMI_MODEL", "minicpm")]


def _check_params(name: str, n: int) -> int:
    if n > MAX_PARAMS:
        raise RuntimeError(f"{name}: {n} parameters > {MAX_PARAMS}")
    return int(n)


def _safetensors_params(path: str) -> int:
    """Parameter count from the safetensors headers (no weights loaded)."""
    import glob
    import json
    import struct
    n = 0
    for f in sorted(glob.glob(os.path.join(path, "*.safetensors"))):
        with open(f, "rb") as fh:
            head = json.loads(fh.read(struct.unpack("<Q", fh.read(8))[0]))
        for k, v in head.items():
            if k != "__metadata__":
                size = 1
                for d in v["shape"]:
                    size *= d
                n += size
    return n


MAX_GPU_UTIL = 0.6      # shared lab GPU: never claim more than 60 % of its memory
START_TRIES = 3
START_WAIT_S = 60


def free_gpu_fraction() -> float | None:
    """Free / total memory of GPU 0 via nvidia-smi, else torch (None when neither can read it)."""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=30).stdout.splitlines()[0]
        free, total = (float(x) for x in out.split(","))
        return free / total if total > 0 else None
    except Exception:  # unified-memory GPUs (GB10) report [N/A]: ask CUDA itself
        try:
            import torch
            free, total = torch.cuda.mem_get_info()
            return free / total if total > 0 else None
        except Exception:
            return None


def pick_gpu_util(free: float | None, wanted: float | None = None) -> float:
    """Utilization that fits the free memory now (5 % margin), never above MAX_GPU_UTIL."""
    want = min(float(wanted if wanted is not None else os.environ.get("DESHMI_GPU_UTIL", "0.5")), MAX_GPU_UTIL)
    if free is None:
        return want
    return round(max(0.0, min(want, free - 0.05)), 3)


def start_vllm(path: str, tries: int = START_TRIES, wait_s: float = START_WAIT_S, sleep=None):
    """Start vLLM on a shared GPU: size the memory share from free memory, retry, then fail clearly."""
    import time
    sleep = sleep or time.sleep
    need = float(os.environ.get("DESHMI_MIN_GPU_UTIL", "0.15"))
    errors = []
    for n in range(1, tries + 1):
        free = free_gpu_fraction()
        util = pick_gpu_util(free)
        if util >= need:
            try:
                from vllm import LLM
                return LLM(path, dtype="bfloat16", seed=0, trust_remote_code=True, gpu_memory_utilization=util,
                           max_model_len=int(os.environ.get("DESHMI_MAX_LEN", "16384")),
                           enforce_eager=os.environ.get("DESHMI_EAGER", "1") != "0")
            except Exception as e:  # out of memory while another job grows: wait and retry
                errors.append(f"try {n}: util={util} free={free}: {type(e).__name__}: {str(e)[:200]}")
        else:
            errors.append(f"try {n}: free GPU memory {free:.0%} gives util {util} < {need} needed")
        if n < tries:
            sleep(wait_s)
    raise RuntimeError("vLLM engine could not start on the shared GPU after "
                       f"{tries} tries ({wait_s:.0f} s apart). Free GPU memory or set DESHMI_GPU_UTIL lower. "
                       + " | ".join(errors))


def load_model():
    """Load the one model once per process; refuse anything over 3B parameters."""
    name = model_name()
    if _STATE["model"] is not None and _STATE["name"] == name:
        return _STATE["model"], _STATE["tok"]
    from huggingface_hub import snapshot_download
    path = snapshot_download(name, revision=REVISIONS.get(name), allow_patterns=_PATTERNS)
    b = backend()
    if b == "mlx":
        import mlx.utils
        from mlx_lm import load
        model, tok = load(path)
        n = _check_params(name, sum(v.size for _, v in mlx.utils.tree_flatten(model.parameters())))
    elif b == "cuda":
        n = _check_params(name, _safetensors_params(path))
        model = start_vllm(path)
        tok = model.get_tokenizer()
    else:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        n = _check_params(name, _safetensors_params(path))
        tok = AutoTokenizer.from_pretrained(path, trust_remote_code=True)
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        model = AutoModelForCausalLM.from_pretrained(path, dtype=torch.bfloat16, trust_remote_code=True).to(dev).eval()
    _STATE.update(model=model, tok=tok, name=name, params=n)
    return model, tok


def model_info() -> dict:
    if _STATE["stub"]:
        return {"model": "stub", "params": 0}
    load_model()
    return {"model": _STATE["name"], "params": _STATE["params"], "backend": backend()}


def _chat_prompt(tok, prompt: str, system: str | None) -> str:
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    try:  # Qwen3.5: non-thinking mode (avoids thinking loops against the token cap)
        return tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, enable_thinking=False)
    except TypeError:
        return tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)


def fit_prompt(tok, prompt: str, system: str | None, max_tokens: int, max_len: int) -> str:
    """Chat text whose prompt + output fits the engine context. An over-long prompt loses a span
    from its middle: the head (question, best-ranked sources) and the last quarter (instructions) stay."""
    text = _chat_prompt(tok, prompt, system)
    encode = getattr(tok, "encode", None)
    if encode is None:
        return text
    room = max_len - max_tokens - 32
    for _ in range(5):
        n = len(encode(text, add_special_tokens=False))
        if n <= room:
            break
        keep = int(len(prompt) * room / n * 0.95)
        tail = keep // 4
        prompt = prompt[:keep - tail] + "\n[... lower-ranked sources cut to fit ...]\n" + prompt[-tail:]
        text = _chat_prompt(tok, prompt, system)
    return text


def generate(prompt: str, max_tokens: int, seed: int = 0, system: str | None = None) -> tuple[str, int]:
    """Return (text, n_generated_tokens). Greedy decoding, fixed seed."""
    if _STATE["stub"]:
        text = "[no model yet]"
        return text, min(len(text.split()), max_tokens)
    model, tok = load_model()
    text = fit_prompt(tok, prompt, system, max_tokens, int(os.environ.get("DESHMI_MAX_LEN", "16384")))
    b = backend()
    if b == "cuda":
        from vllm import SamplingParams
        o = model.generate([text], SamplingParams(temperature=0.0, max_tokens=max_tokens, seed=seed),
                           use_tqdm=False)[0].outputs[0]
        return o.text, len(o.token_ids)
    if b == "hf":
        import torch
        torch.manual_seed(seed)
        ids = tok(text, return_tensors="pt", add_special_tokens=False).to(model.device)
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=max_tokens, do_sample=False)
        new_ids = out[0, ids["input_ids"].shape[1]:]
        return tok.decode(new_ids, skip_special_tokens=True), int(new_ids.shape[0])
    import mlx.core as mx
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_sampler
    mx.random.seed(seed)
    out, n = [], 0
    for r in stream_generate(model, tok, text, max_tokens=max_tokens, sampler=make_sampler(temp=0.0)):
        out.append(r.text)
        n = r.generation_tokens
    return "".join(out), int(n)


def budgeted_generate(budget: Budget, prompt: str, max_tokens: int, seed: int = 0,
                      purpose: str = "", system: str | None = None) -> str:
    """The only way the pipeline calls the model: reserve, generate, charge."""
    allowed = budget.reserve(max_tokens)
    text, n = generate(prompt, allowed, seed, system=system)
    budget.charge(n, purpose)
    return text
