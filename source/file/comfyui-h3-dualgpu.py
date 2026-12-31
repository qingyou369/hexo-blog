"""Kaggle 双 T4 / ComfyUI MiniMax H3 DiT 张量并行 · FP32 v2。
将整份脚本粘贴到一个 Python 单元，或使用 %run -i。开启 GPU T4 x2 和 Internet。
重跑前请确保队列空闲。启动时自动安装 H3 INT8 → FP32 补丁，无需另跑补丁单元。
采样后执行 show_tp_status() 查看双卡合计的峰值和超出 FP16 范围的元素个数。
内嵌文生、图生视频工作流，支持 4 步 Turbo 和模型原生音频。
Workflows 中带 VAE2 的版本使用双 GPU 视频解码。
VIDEO_GUIDE_VAE2 可上传短视频，让多帧 VAE 编码、DiT 去噪和视频 VAE 解码都用双卡。
每个阶段（文本编码、VAE 编码、DiT 去噪、视频/音频解码）结束后立即释放两张卡的显存；
每个任务结束后再清一次缓存对象和内存。
同一会话可复用 /tmp/ComfyUI/models 下之前下载的匹配权重。
"""

import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
import zlib

# ==================== 配置 ====================
ROOT = Path("/tmp/ComfyUI-H3-TP")
MODEL_DIR = Path("/tmp/ComfyUI/models")  # 复用旧 H3 模型缓存，可换更大的挂载盘
PORT = 8190
DURATION = 2.0                         # 24 FPS，帧数按 H3 模板的 17k+5 网格取整
MEGAPIXELS = 0.1                       # 低分辨率验证，成功后可尝试 0.2 / 0.4
TURBO_STEPS = 4
START_TUNNEL = True
UPDATE_PLUGIN = False                  # 同一会话保留已安装提交，True 拉取更新
PROMPT = ("Cinematic live-action shot. A small orange cat walks slowly on a rainy street, "
          "neon lights reflecting in puddles. Slow tracking camera, natural motion. "
          "Audio: gentle rain and quiet footsteps. No subtitles or watermarks.")
# ===============================================

LOCAL_URL = f"http://127.0.0.1:{PORT}"
COMFY_REPO = "https://github.com/Comfy-Org/ComfyUI.git"
COMFY_TAG = "v0.37.0"
PLUGIN_REPO = "https://github.com/MrKK4/ComfyUI-MultiGPU-Kaggle.git"
PLUGIN_FOLDER = "ComfyUI-MultiGPU-Kaggle"
TP_NODE = "UNETLoaderH3TensorParallel"
DUAL_VAE_NODE = "VAEDecodeH3DualGPU"
DUAL_VAE_ENCODE_NODE = "VAEEncodeH3DualGPU"
VIDEO_GUIDE_NODE = "KaggleH3VideoGuideDualGPU"
VIDEO_GUIDE_WORKFLOW = "MiniMax_H3_DualT4_TP_VIDEO_GUIDE_VAE2"
VAE_HELPER_DEVICE = "cuda:1"
GIB = 1024 ** 3
TP_SERVICES = globals().setdefault("_kaggle_h3_tp_services", {})

# ComfyUI 旧权重使用文件头，新权重使用按层存放的 UTF-8 JSON 张量。
# 这一函数也会写入 TP 插件，供第一次创建权重分片时读取。
QUANT_METADATA_READER = '''def _h3_tp_read_quant_layers(checkpoint):
    metadata = checkpoint.metadata() or {}
    legacy = metadata.get("_quantization_metadata")
    layers = dict(json.loads(legacy)["layers"]) if legacy is not None else {}
    suffix = ".comfy_quant"
    for key in checkpoint.keys():
        if not key.startswith("blocks.") or not key.endswith(suffix):
            continue
        data = checkpoint.get_tensor(key)
        if data.ndim != 1 or data.dtype != torch.uint8:
            raise ValueError(f"MiniMax H3 quantization tensor {key} must be 1-D uint8")
        config = json.loads(bytes(data.tolist()))
        if not isinstance(config, dict):
            raise ValueError(f"MiniMax H3 quantization tensor {key} must describe an object")
        layers[key.removesuffix(suffix)] = config
    if not layers:
        raise ValueError("MiniMax H3 checkpoint has no INT8 ConvRot quantization metadata")
    return layers
'''

VIDEO_GUIDE_SOURCE = '''
import logging
import time

import comfy.model_management
import folder_paths
import nodes
import torch


class DualVideoEncoder:
    def __init__(self, vae, model_name, device):
        self.vae = vae
        self.model_name = model_name
        self.device = device

    def encode(self, images):
        encoder = nodes.NODE_CLASS_MAPPINGS["VAEEncodeH3DualGPU"]()
        start = time.perf_counter()
        result, = encoder.encode(images, self.vae, self.model_name, self.device)
        logging.info("[H3 video guide] Encoded %d frames in %.2f s",
                     images.shape[0], time.perf_counter() - start)
        # The plugin's encoder has joined its worker. Free it before sampling.
        device = torch.device(self.device)
        if device != torch.device(self.vae.device):
            comfy.model_management.free_memory(1e30, device)
        return result["samples"]


class KaggleH3VideoGuideDualGPU:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "positive": ("CONDITIONING",),
            "latent": ("LATENT",),
            "vae": ("VAE",),
            "image": ("IMAGE",),
            "helper_vae_name": (folder_paths.get_filename_list("vae"),),
            "helper_device": (["cuda:0", "cuda:1"],),
        }}

    RETURN_TYPES = ("CONDITIONING",)
    RETURN_NAMES = ("positive",)
    FUNCTION = "add_guide"
    CATEGORY = "model/conditioning/minimax"

    def add_guide(self, positive, latent, vae, image, helper_vae_name, helper_device):
        from comfy_extras.nodes_minimax_h3 import FRAME_PER_TOKEN

        video, _ = latent["samples"].unbind()
        target_frames = sum(FRAME_PER_TOKEN[i % len(FRAME_PER_TOKEN)]
                            for i in range(video.shape[2]))
        # One short opening guide leaves the rest of the target for the prompt.
        frames = image[:min(22, target_frames)]
        guide = nodes.NODE_CLASS_MAPPINGS["MiniMaxH3AddGuide"]
        encoder = DualVideoEncoder(vae, helper_vae_name, helper_device)
        return guide.execute(positive=positive, latent=latent, frame_idx=0,
                             vae=encoder, image=frames).result


NODE_CLASS_MAPPINGS = {"KaggleH3VideoGuideDualGPU": KaggleH3VideoGuideDualGPU}
'''

# 写成 ComfyUI 进程里的模块：按阶段释放显存。
MEMORY_SOURCE = '''
import ctypes
from functools import wraps
import gc
import logging
import sys

import comfy.model_management
import comfy.samplers
import comfy.sd
import nodes
import psutil
import torch

MIB = 1024 ** 2
_depth = 0


def node_module(node_name):
    node = nodes.NODE_CLASS_MAPPINGS.get(node_name)
    return sys.modules.get(node.__module__) if node is not None else None


def gpus():
    return [torch.device("cuda", i) for i in range(torch.cuda.device_count())]


def free_mib():
    return [torch.cuda.mem_get_info(device)[0] // MIB for device in gpus()]


def trim_cuda_cache():
    for device in gpus():
        torch.cuda.synchronize(device)
        with torch.cuda.device(device):
            torch.cuda.empty_cache()


def release_dit():
    """插件自带的 release_gpu 没清模块级 _SHARD_CACHE，这里把所有引用都断开。"""
    tp = node_module("UNETLoaderH3TensorParallel")
    for instance in getattr(tp, "_INSTANCES", {}).values():
        instance.release(drop_shards=True)           # 交换缓冲和实例上的分片引用
        instance.lora, instance.lora_sig = None, ()  # LoRA 旁路张量也在 GPU 上
    getattr(tp, "_SHARD_CACHE", {}).clear()          # 分片的最后一个强引用


def release_gpu(stage):
    """卸载两张卡上的全部模型，下个阶段需要时再加载。"""
    for device in gpus():
        torch.cuda.synchronize(device)
    before = free_mib()
    release_dit()
    for device in gpus():
        comfy.model_management.free_memory(1e30, device)
    gc.collect()
    trim_cuda_cache()
    logging.info("[H3 memory] %s done, GPU free MiB %s -> %s", stage, before, free_mib())


def release_after(owner, name, stage):
    original = getattr(owner, name)

    @wraps(original)
    def wrapped(*args, **kwargs):
        global _depth
        _depth += 1
        try:
            return original(*args, **kwargs)
        finally:
            _depth -= 1
            # 只在最外层释放：内部嵌套调用时模型还在用。
            if _depth == 0:
                model = getattr(args[0], "first_stage_model", None)
                label = stage if model is None else f"{stage} ({type(model).__name__})"
                try:
                    release_gpu(label)
                except Exception:
                    logging.exception("[H3 memory] Release after %s failed", label)

    setattr(owner, name, wrapped)


def release_all(executor):
    """任务结束（成功、报错或中断）：显存之外再清缓存对象和内存。"""
    process = psutil.Process()
    before_ram = process.memory_info().rss // MIB
    executor.reset()
    release_gpu("prompt")
    comfy.model_management.free_memory(1e30, torch.device("cpu"))
    getattr(node_module("UNETLoaderH3TensorParallel"), "_INSTANCES", {}).clear()
    getattr(node_module("VAEDecodeH3DualGPU"), "_HELPERS", {}).clear()
    gc.collect()
    trim_cuda_cache()
    empty_host_cache = getattr(getattr(torch, "accelerator", None), "empty_host_cache", None)
    if empty_host_cache is None:
        empty_host_cache = getattr(torch._C, "_host_emptyCache", None)
    if empty_host_cache is not None:
        empty_host_cache()
    malloc_trim = getattr(ctypes.CDLL(None), "malloc_trim", None)
    if malloc_trim is not None:
        malloc_trim(0)
    logging.info("[H3 memory] Prompt cleanup: GPU reserved MiB %s, process RSS MiB %s -> %s",
                 [torch.cuda.memory_reserved(device) // MIB for device in gpus()],
                 before_ram, process.memory_info().rss // MIB)


class PromptMemory:
    def __init__(self):
        self.ran = False

    def next_item(self, queue, timeout):
        item = queue.get(timeout=timeout)
        self.ran |= item is not None
        return item

    def after_iteration(self, queue, executor, flags):
        manual = flags.get("unload_models", flags.get("free_memory", False))
        if not (self.ran or manual):
            return
        self.ran = False
        try:
            release_all(executor)
        except Exception:
            logging.exception("[H3 memory] Prompt cleanup failed")


for owner, name, stage in (
    (comfy.sd.CLIP, "encode_from_tokens_scheduled", "text encode"),
    (comfy.sd.CLIP, "encode_from_tokens", "text encode"),
    (comfy.sd.VAE, "encode", "VAE encode"),
    (comfy.sd.VAE, "encode_tiled", "VAE encode"),
    (comfy.sd.VAE, "decode", "VAE decode"),
    (comfy.sd.VAE, "decode_tiled", "VAE decode"),
    (comfy.samplers.CFGGuider, "sample", "DiT sampling"),
):
    release_after(owner, name, stage)

prompt_memory = PromptMemory()
'''

MANIFEST = [
    {
        'repo': 'Comfy-Org/MiniMax-H3',
        'revision': '014cd40f7e177756c6b2473c0d93b1c89a790dd2',
        'file': 'diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors',
        'size': 20970379616,
        'sha256': 'e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a',
        'folder': 'diffusion_models',
    },
    {
        'repo': 'Comfy-Org/MiniMax-H3',
        'revision': '54472221d27c695fca9621b0c3ed52f06c4af707',
        'file': 'text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',
        'size': 15687142551,
        'sha256': '35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6',
        'folder': 'text_encoders',
    },
    {
        'repo': 'Comfy-Org/MiniMax-H3',
        'revision': '54472221d27c695fca9621b0c3ed52f06c4af707',
        'file': 'vae/minimax_h3_video_vae_fp16.safetensors',
        'size': 5207808496,
        'sha256': '7c1f131492e7eddacaac9069a61b81bdd39de5cc96561e677c5eab1cdce5e522',
        'folder': 'vae',
    },
    {
        'repo': 'Comfy-Org/MiniMax-H3',
        'revision': '54472221d27c695fca9621b0c3ed52f06c4af707',
        'file': 'vae/minimax_h3_audio_vae_fp32.safetensors',
        'size': 605254808,
        'sha256': '8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48',
        'folder': 'vae',
    },
    {
        'repo': 'Comfy-Org/MiniMax-H3',
        'revision': '54472221d27c695fca9621b0c3ed52f06c4af707',
        'file': 'loras/minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors',
        'size': 1956192992,
        'sha256': 'c396a9a06f58399e9df9754b18299818d84a2ddd371724ba48fe4a41221437dc',
        'folder': 'loras',
    },
]

# 两份原始 ComfyUI 模板的压缩数据。
TEMPLATE_BUNDLE = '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'


def run(*args, cwd=None):
    subprocess.run(list(map(str, args)), cwd=cwd, check=True)


def tail(path):
    path = Path(path)
    if not path.exists():
        return "尚无日志"
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 12000))
        return f.read().decode("utf-8", "replace")


def request_json(path, timeout=10):
    # 本地服务不经过 Notebook 的 HTTP_PROXY。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(LOCAL_URL + path, timeout=timeout) as r:
        return json.load(r)


def ready():
    try:
        return "system" in request_json("/system_stats", timeout=2)
    except Exception:
        return False


def stop_owned(name):
    process = TP_SERVICES.pop(name, None)
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def prepare_python_env(env_dir, base_python):
    """跳过 ensurepip，修复上次失败留下的半成品 venv，不删除已有依赖。"""
    env_dir = Path(env_dir)
    python = env_dir / "bin/python"
    # 每次重写解释器配置；不能只判断 bin/python 是否存在。
    run(base_python, "-m", "venv", "--without-pip", "--system-site-packages", env_dir)
    probe = subprocess.run([str(python), "-c",
        "import sys; print(sys.prefix); assert sys.prefix != sys.base_prefix"],
        capture_output=True, text=True)
    if probe.returncode or Path(probe.stdout.strip()).resolve() != env_dir.resolve():
        raise RuntimeError("虚拟环境解释器检查失败：" + probe.stderr[-3000:])
    pip_probe = subprocess.run([str(python), "-m", "pip", "--version"],
                               capture_output=True, text=True)
    if pip_probe.returncode:
        # pip 官方支持使用外部 pip 管理尚未安装 pip 的虚拟环境。
        manager = subprocess.run([str(base_python), "-m", "pip", "--version"],
                                 capture_output=True, text=True)
        if manager.returncode:
            raise RuntimeError("Notebook 的 Python 也无法调用 pip：" + manager.stderr[-3000:])
        result = subprocess.run([str(base_python), "-m", "pip", "--python", str(python),
                                 "install", "--no-cache-dir", "pip"], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError("用外部 pip 初始化虚拟环境失败：\n" +
                               result.stdout[-2000:] + result.stderr[-4000:])
        run(python, "-m", "pip", "--version")
    else:
        print(pip_probe.stdout.strip(), flush=True)
    return python


def download_model(item):
    target = model_path(item)
    target.parent.mkdir(parents=True, exist_ok=True)
    if verify(target, item):
        print("复用：", target.name, flush=True)
        return
    temporary = target.with_name(target.name + ".part")
    url = f"https://huggingface.co/{item['repo']}/resolve/{item['revision']}/{item['file']}"
    for attempt in range(1, 4):
        try:
            offset = temporary.stat().st_size if temporary.exists() else 0
            if offset >= item["size"]:
                if verify(temporary, item):
                    temporary.replace(target)
                    return
                temporary.unlink()
                offset = 0
            headers = {"User-Agent": "Kaggle-ComfyUI-H3/1.0"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            print(f"下载 {target.name}，已完成 {offset / 2**30:.2f} GiB，尝试 {attempt}/3", flush=True)
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
                append = offset > 0 and r.status == 206
                if append and not r.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                    raise RuntimeError("服务端断点位置不符")
                if r.status not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status}")
                if r.status == 206 and not append:
                    raise RuntimeError("意外的部分文件响应")
                received = offset if append else 0
                last_print = time.monotonic()
                with temporary.open("ab" if append else "wb") as f:
                    while True:
                        chunk = r.read(8 * 1024 * 1024)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > item["size"]:
                            raise RuntimeError("下载大小超过预期")
                        f.write(chunk)
                        if time.monotonic() - last_print > 20:
                            print(f"  {received / 2**30:.2f} / {item['size'] / 2**30:.2f} GiB", flush=True)
                            last_print = time.monotonic()
            if not verify(temporary, item):
                if temporary.stat().st_size == item["size"]:
                    temporary.unlink()  # 完整但摘要错误的文件不能续传
                raise RuntimeError("文件长度或 SHA-256 不符")
            temporary.replace(target)
            return
        except Exception as e:
            print(f"下载失败：{type(e).__name__}: {e}", flush=True)
            if attempt == 3:
                raise RuntimeError(f"下载 {target.name} 失败；保留断点，下次重跑可续传。") from e
            time.sleep(2 * attempt)


def iter_graphs(workflow):
    yield workflow
    for graph in workflow.get("definitions", {}).get("subgraphs", []):
        yield graph


def set_widget(node, key, value):
    named = node.get("widgets_values_named", {})
    if key not in named:
        return
    keys = list(named)
    index = keys.index(key)
    if index < len(node.get("widgets_values", [])):
        node["widgets_values"][index] = value
    named[key] = value


def clone_repo(url, folder, *, tag=None, update=False):
    if not folder.exists():
        args = ["git", "clone", "--depth", "1"]
        if tag:
            args.extend(["--branch", tag])
        run(*args, url, folder)
    elif not (folder / ".git").is_dir():
        raise RuntimeError(f"{folder} 已存在但不是 Git 仓库，请调整 ROOT。")
    else:
        origin = subprocess.check_output(["git", "remote", "get-url", "origin"],
                                         cwd=folder, text=True).strip()
        if origin.rstrip("/").removesuffix(".git") != url.removesuffix(".git"):
            raise RuntimeError(f"{folder} 的 Git 来源与脚本不同，请调整 ROOT。")
        if tag:
            actual = subprocess.check_output(["git", "tag", "--points-at", "HEAD"],
                                             cwd=folder, text=True).splitlines()
            if tag not in actual:
                raise RuntimeError(f"{folder} 需要 {tag}，请调整 ROOT。")
        elif update:
            run("git", "pull", "--ff-only", cwd=folder)
    revision = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"],
                                       cwd=folder, text=True).strip()
    print(f"{folder.name} 版本 {revision}", flush=True)


def compatible_tp_source(source):
    legacy_lookup = 'json.loads(f.metadata()["_quantization_metadata"])["layers"]'
    if legacy_lookup not in source:
        return source
    function = "\ndef _load_shards("
    if source.count(legacy_lookup) != 1 or source.count(function) != 1:
        raise RuntimeError("TP 插件的加载函数发生变化，无法应用量化信息兼容修复。")
    result = source.replace(legacy_lookup, "_h3_tp_read_quant_layers(f)", 1)
    return result.replace(function, "\n\n" + QUANT_METADATA_READER + function, 1)


H3_FP32_FIX = r'''
# >>> H3 FP32 FIX >>>
_fix_stats = {}  # (层名, 显卡) -> (最大绝对值, 超出 fp16 的个数)，采样结束才读回 CPU


def _lin(x, w, act=None, name="out_proj", keep_fp32=False):
    # out_proj / fc2 的两卡结果还要在 fp16 里相加，所以上限取一半
    limit = 65504.0 if name == "qkv" else 32752.0
    out = None
    for s in range(0, x.shape[0], 1024):  # 分块，控制 fp32 临时显存
        y = ck_cuda.int8_linear(x[s:s + 1024], w[0], w[1], convrot=True, convrot_groupsize=256,
                               input_act=act, out_dtype=torch.float32)
        low, high = torch.aminmax(y)
        peak = torch.maximum(-low, high)
        over = (y > 65504.0).sum() + (y < -65504.0).sum()
        key = (name, str(y.device))
        if key in _fix_stats:
            peak = torch.maximum(peak, _fix_stats[key][0])
            over = over + _fix_stats[key][1]
        _fix_stats[key] = (peak, over)
        if not keep_fp32:
            y = y.clamp_(-limit, limit).half()
        if out is None:
            out = y.new_empty((x.shape[0], y.shape[1]))
        out[s:s + 1024] = y
    return out


def _fix_qkv(self, x, sh, shift, scale, segs, lora):
    h = h3._mod_scale_shift(comfy.rmsnorm.rms_norm(x, sh["norm1"], self.eps1), shift, scale, segs).to(torch.float16)
    out = _lin(h, sh["qkv"], name="qkv")
    if "attn.qkv_proj" in lora:
        out += _lora(h, lora["attn.qkv_proj"])
        out.clamp_(-65504.0, 65504.0)
    return out


def _fix_mlp(self, x, sh, shift, scale, segs, lora):
    h = h3._mod_scale_shift(comfy.rmsnorm.rms_norm(x, sh["norm2"], self.eps2), shift, scale, segs).to(torch.float16)
    a = _lin(h, sh["fc1"], name="fc1", keep_fp32=True)  # fc1 结果全程 fp32，不裁剪
    if "mlp.fc1" in lora:
        a += _lora(h, lora["mlp.fc1"])
    a[..., a.shape[-1] // 2:].mul_(1.0 / S)
    out = _lin(a, sh["fc2"], act="swiglu", name="fc2")
    if "mlp.fc2" in lora:
        gate, up = a.chunk(2, dim=-1)
        side = torch.nn.functional.silu(gate).mul_(up).clamp_(-65504.0, 65504.0).half()
        out += _lora(side, lora["mlp.fc2"])
        out.clamp_(-32752.0, 32752.0)
    return out


H3TensorParallel._qkv = _fix_qkv
H3TensorParallel._mlp = _fix_mlp
_fix_original_prepare = _prepare_sampling


def _prepare_sampling(tp, executor, *args, **kwargs):
    _fix_stats.clear()
    try:
        return _fix_original_prepare(tp, executor, *args, **kwargs)
    finally:
        for name in ("qkv", "out_proj", "fc1", "fc2"):
            found = [v for k, v in _fix_stats.items() if k[0] == name]
            if found:
                peak = torch.stack([p.cpu() for p, _ in found]).amax().item()
                over = sum(int(o.item()) for _, o in found)
                logger.warning("[H3 FIX] %s peak=%.6g over_fp16=%d", name, peak, over)
        _fix_stats.clear()
# <<< H3 FP32 FIX <<<
'''


FP32_MARK = re.compile(r"(?m)^[ \t]*#\s*>>>[ \t]+H3 FP32 FIX[ \t]+>>>[ \t]*$")


def strip_tp_fp32(source):
    """旧单元只写了起始标记。按顶层定义移除旧补丁，保留其他代码。"""
    parts = FP32_MARK.split(source)
    if len(parts) == 1:
        return source
    clean = parts[0].rstrip("\n") + "\n"
    functions = {"_lin", "_fix_qkv", "_fix_mlp", "_prepare_sampling"}
    variables = {"_fix_stats", "_fix_original_prepare"}
    for part in parts[1:]:
        block, _, after = part.partition("# <<< H3 FP32 FIX <<<")
        lines = block.splitlines(keepends=True)
        for node in ast.parse(block).body:
            if isinstance(node, ast.FunctionDef) and node.name in functions:
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            elif isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                is_var = isinstance(target, ast.Name) and target.id in variables
                is_hook = (isinstance(target, ast.Attribute) and target.attr in {"_qkv", "_mlp"}
                           and isinstance(target.value, ast.Name) and target.value.id == "H3TensorParallel")
                if not (is_var or is_hook):
                    continue
                start = node.lineno
            else:
                continue
            for index in range(start - 1, node.end_lineno):
                lines[index] = ""
        remaining = ("".join(lines) + after).strip("\n")
        if remaining.strip():
            clean += "\n" + remaining + "\n"
    return clean


def tp_fp32_source(source):
    source = strip_tp_fp32(source)
    required = ("class H3TensorParallel:", "def _qkv(", "def _mlp(", "def _lin(",
                "def _prepare_sampling(", "ck_cuda.int8_linear(", 'out = _lin(xs_, shs[r]["out"])')
    if any(token not in source for token in required):
        raise RuntimeError("双卡插件接口已变化，无法安全应用 H3 FP32 补丁。")
    # 上游在 _lin 返回后才叠加 out_proj LoRA。和 fc2 一样，交换前再限制每卡的结果。
    lora_line = '                    out += _lora(xs_, lo[r]["attn.out_proj"])'
    clamp = "                    out.clamp_(-32752.0, 32752.0)  # H3 FP32 out_proj LoRA"
    if source.count(lora_line) != 1:
        raise RuntimeError("插件 out_proj 的 LoRA 计算已变化，无法应用双卡限幅。")
    if clamp not in source:
        end = source.index("\n", source.index(lora_line))
        source = source[:end] + "\n" + clamp + source[end:]
    return source.rstrip("\n") + "\n" + H3_FP32_FIX


def write_tp_loader(loader, source):
    compile(source, str(loader), "exec")
    temporary = loader.with_suffix(".tp-patch.tmp")
    try:
        temporary.write_text(source, encoding="utf-8")
        temporary.replace(loader)
    finally:
        temporary.unlink(missing_ok=True)


def backup_tp_patch(loader):
    data = loader.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:16]
    backup = loader.with_name(f"{loader.name}.{digest}.bak")
    if not backup.exists():
        with backup.open("xb") as output:
            output.write(data)
    if backup.read_bytes() != data:
        raise RuntimeError(f"旧补丁备份校验失败，未改写插件：{backup}")
    print("已备份旧版双卡插件：", backup, flush=True)


def install_tp_plugin(folder):
    loader = folder / "h3_tensor_parallel.py"
    restore = None
    if UPDATE_PLUGIN and loader.is_file() and (folder / ".git").is_dir():
        current = loader.read_text(encoding="utf-8")
        original = subprocess.check_output(
            ["git", "show", "HEAD:h3_tensor_parallel.py"], cwd=folder, text=True,
        )
        # 仅当去掉补丁后与仓库版本一致时才还原，以便 git pull。
        if current != original:
            compatible = compatible_tp_source(original)
            clean = strip_tp_fp32(current)
            if clean in (original, compatible, strip_tp_fp32(tp_fp32_source(compatible))):
                if FP32_MARK.search(current) and current != tp_fp32_source(compatible):
                    backup_tp_patch(loader)
                restore = current
                write_tp_loader(loader, original)
    try:
        clone_repo(PLUGIN_REPO, folder, update=UPDATE_PLUGIN)
    except BaseException:
        if restore is not None and loader.read_text(encoding="utf-8") == original:
            write_tp_loader(loader, restore)
        raise
    source = loader.read_text(encoding="utf-8")
    patched = tp_fp32_source(compatible_tp_source(source))
    if patched != source:
        if FP32_MARK.search(source):
            backup_tp_patch(loader)
        write_tp_loader(loader, patched)
    else:
        compile(patched, str(loader), "exec")
    if "def _h3_tp_read_quant_layers(" in patched:
        print("双卡加载器量化元数据兼容检查通过（文件头 / .comfy_quant）。", flush=True)
    print("H3 FP32 v2 补丁已就位，采样后可用 show_tp_status() 查看 [H3 FIX] 统计。", flush=True)


def model_path(item):
    return MODEL_DIR / item["folder"] / Path(item["file"]).name


def verify(path, item):
    path = Path(path)
    if not path.is_file() or path.stat().st_size != item["size"]:
        return False
    stat = path.stat()
    signature = [str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size,
                 stat.st_mtime_ns, stat.st_ctime_ns, item["sha256"]]
    # 校验好的完整文件按身份和时间戳复用，小文件记录放在运行目录。
    record = ROOT / "verified" / f"{model_path(item).name}.json"
    if path == model_path(item):
        try:
            if json.loads(record.read_text(encoding="utf-8")) == signature:
                return True
        except (OSError, ValueError):
            pass
    print("校验 SHA-256：", path.name, flush=True)
    with path.open("rb") as handle:
        correct = hashlib.file_digest(handle, "sha256").hexdigest() == item["sha256"]
    if correct and path == model_path(item):
        record.parent.mkdir(exist_ok=True)
        record.write_text(json.dumps(signature), encoding="utf-8")
    return correct


def remaining_download_bytes():
    needed = 0
    for item in MANIFEST:
        target = model_path(item)
        if target.is_file() and target.stat().st_size == item["size"]:
            continue
        part = target.with_name(target.name + ".part")
        partial = part.stat().st_size if part.is_file() else 0
        needed += item["size"] - min(partial, item["size"])
    return needed


def find_gpu_driver():
    if shutil.which("nvidia-smi") is None:
        raise RuntimeError("找不到 NVIDIA GPU，请在 Kaggle 启用 GPU T4 x2。")
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version",
         "--format=csv,noheader,nounits"],
        capture_output=True, text=True, check=True, timeout=20,
    )
    print(result.stdout.strip(), flush=True)
    rows = [line.split(",") for line in result.stdout.splitlines() if line.strip()]
    if len(rows) < 2:
        raise RuntimeError("需要两张可见 CUDA GPU，请选 GPU T4 x2。")
    return int(rows[0][-1].strip().split(".", 1)[0])


TORCH_PROBE = """
import json, torch
assert torch.cuda.is_available(), 'CUDA 不可用'
assert torch.cuda.device_count() == 2, '需要两张可见 CUDA GPU'
print(json.dumps({'torch': str(torch.__version__), 'cuda': torch.version.cuda,
                  'devices': [torch.cuda.get_device_name(i) for i in range(2)]}))
"""

CONVROT_PROBE = """
import av
import comfy_aimdo
import torch
from comfy_kitchen.backends.cuda import int8_linear
assert torch.cuda.is_available() and torch.cuda.device_count() == 2
for i in range(2):
    device = f'cuda:{i}'
    with torch.cuda.device(device), torch.inference_mode():
        x = torch.ones((128, 256), device=device, dtype=torch.float16)
        w = torch.ones((256, 256), device=device, dtype=torch.int8)
        scale = torch.full((256,), 0.01, device=device, dtype=torch.float32)
        y = int8_linear(x, w, scale, out_dtype=torch.float32, convrot=True,
                        convrot_groupsize=256)
        # 验证实际使用的 fc1 FP32 输出 → SwiGLU → fc2 INT8 路径。
        a = torch.cat((y, y / 64.0), dim=-1)
        z = int8_linear(a, w, scale, out_dtype=torch.float32, convrot=True,
                        convrot_groupsize=256, input_act="swiglu")
        torch.cuda.synchronize(device)
        for stage, output in (("ConvRot", y), ("SwiGLU", z)):
            assert output.dtype == torch.float32 and output.shape == x.shape, (device, stage, output.dtype, output.shape)
            assert torch.isfinite(output).all().item(), f'{device} {stage} INT8 → FP32 输出异常'
        print(f'{device} {torch.cuda.get_device_name(i)} INT8 → FP32 ConvRot / SwiGLU 自检通过', flush=True)
"""


def python_probe(python, code, *args):
    return subprocess.run([str(python), "-c", code, *map(str, args)], cwd=ROOT, text=True,
                          capture_output=True, timeout=90)


def validate_tp_checkpoint(python):
    code = """
import json
import sys
import torch
from safetensors import safe_open
""" + QUANT_METADATA_READER + """
with safe_open(sys.argv[1], framework="pt", device="cpu") as checkpoint:
    layers = _h3_tp_read_quant_layers(checkpoint)
    keys = set(checkpoint.keys())
    for name in ("attn.qkv_proj", "attn.out_proj", "mlp.fc1", "mlp.fc2"):
        layer = f"blocks.0.{name}"
        config = layers.get(layer, {})
        if config.get("format") != "int8_tensorwise" or not config.get("convrot"):
            raise ValueError(f"{layer}: expected INT8 ConvRot, got {config}")
        if config.get("convrot_groupsize", 256) != 256:
            raise ValueError(f"{layer}: TP expects ConvRot group size 256")
        if any(layer + suffix not in keys for suffix in (".weight", ".weight_scale")):
            raise ValueError(f"{layer}: missing weight or weight_scale")
    source = "safetensors header" if (checkpoint.metadata() or {}).get("_quantization_metadata") else ".comfy_quant"
print(f"H3 INT8 ConvRot metadata checked ({source}).")
"""
    probe = python_probe(python, code, model_path(MANIFEST[0]))
    if probe.returncode:
        raise RuntimeError("H3 权重量化配置自检失败：\n" + probe.stderr[-4500:])
    print(probe.stdout.strip(), flush=True)


def install_cu130(python, driver_major):
    if driver_major < 580:
        raise RuntimeError(f"当前 NVIDIA 驱动主版本 {driver_major} 无法加载 CUDA 13。"
                           "当前环境的 ConvRot 自检也未通过，请使用 Kaggle 最新 GPU 环境。")
    print("在独立环境中安装分支验证过的 PyTorch 2.10 CUDA 13.0。", flush=True)
    run(python, "-m", "pip", "install", "-q", "--no-cache-dir",
        "--index-url", "https://download.pytorch.org/whl/cu130",
        "torch==2.10.0+cu130", "torchvision==0.25.0+cu130", "torchaudio==2.10.0+cu130")


def install_comfy_requirements(python, hardware):
    constraints = ROOT / "constraints-h3-tp.txt"
    constraints.write_text(f"torch=={hardware['torch']}\n", encoding="utf-8")
    run(python, "-m", "pip", "install", "-q", "--no-cache-dir",
        "-c", constraints, "-r", ROOT / "requirements.txt",
        "comfy-kitchen==0.2.35", "comfy-aimdo==0.5.5")


def prepare_runtime(driver_major):
    python = prepare_python_env(ROOT.parent / "h3-tp-python-env", sys.executable)
    native = python_probe(python, TORCH_PROBE)
    tried_cu130 = native.returncode != 0
    if tried_cu130:
        print(native.stderr[-3000:], flush=True)
        install_cu130(python, driver_major)
        native = python_probe(python, TORCH_PROBE)
    if native.returncode:
        raise RuntimeError("两卡 PyTorch 自检失败：\n" + native.stderr[-4000:])
    hardware = json.loads(native.stdout.strip().splitlines()[-1])
    install_comfy_requirements(python, hardware)
    probe = python_probe(python, CONVROT_PROBE)
    if probe.returncode and not tried_cu130 and hardware["torch"] != "2.10.0+cu130":
        print("当前 PyTorch 的 ConvRot 自检未通过：\n" + probe.stderr[-4000:], flush=True)
        install_cu130(python, driver_major)
        native = python_probe(python, TORCH_PROBE)
        if native.returncode:
            raise RuntimeError("CUDA 13.0 PyTorch 自检失败：\n" + native.stderr[-4000:])
        hardware = json.loads(native.stdout.strip().splitlines()[-1])
        install_comfy_requirements(python, hardware)
        probe = python_probe(python, CONVROT_PROBE)
    if probe.returncode:
        raise RuntimeError("两卡 INT8 ConvRot 自检失败，尚未下载模型：\n" + probe.stderr[-5000:])
    print(f"PyTorch {hardware['torch']} / CUDA {hardware['cuda']}", flush=True)
    print(probe.stdout.strip(), flush=True)
    return python


def patch_workflow(workflow):
    dit, text_encoder, video_vae, _, turbo = MANIFEST
    replacements = {
        "minimax_h3_fl2va_pruned_int8_convrot.safetensors": model_path(dit).name,
        "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors": model_path(text_encoder).name,
        "minimax_h3_video_vae_int8_convrot.safetensors": model_path(video_vae).name,
        "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors": model_path(turbo).name,
    }

    def replace(value):
        if isinstance(value, str):
            return replacements.get(value, value)
        if isinstance(value, list):
            return [replace(element) for element in value]
        if isinstance(value, dict):
            return {key: replace(element) for key, element in value.items()}
        return value

    workflow = replace(workflow)
    loaders = 0
    for graph in iter_graphs(workflow):
        for node in graph["nodes"]:
            kind = node["type"]
            named = node.get("widgets_values_named", {})
            if kind == "UNETLoader":
                # 保留 MODEL 输出和子图参数连接，TP 节点只有 unet_name 控件。
                if any(item["name"] != "unet_name" for item in node.get("inputs", [])):
                    raise RuntimeError("H3 模板的加载器连接发生变化。")
                node["type"] = TP_NODE
                node["title"] = "H3 DiT · 双 T4 张量并行"
                node["widgets_values"] = [model_path(dit).name]
                node["widgets_values_named"] = {"unet_name": model_path(dit).name}
                node.setdefault("properties", {})["Node name for S&R"] = TP_NODE
                loaders += 1
            elif kind == "CLIPLoader":
                # 默认设备由 ComfyUI 管理，采样前可卸载文本编码器为 TP 腾出显存。
                set_widget(node, "device", "default")
            elif kind in ("VAELoader", "LoraLoaderModelOnly"):
                node.get("properties", {}).pop("models", None)
            if kind in ("ResolutionSelector", "ImageScaleToTotalPixels"):
                set_widget(node, "megapixels", MEGAPIXELS)
            if "unet_name" in named and "prompt" in named:
                set_widget(node, "prompt", PROMPT)
                set_widget(node, "value_1", DURATION)
                set_widget(node, "value", True)
                set_widget(node, "value_2", TURBO_STEPS)
            if kind == "PrimitiveFloat" and "duration" in node.get("title", ""):
                set_widget(node, "value", DURATION)
            if kind == "PrimitiveBoolean":
                set_widget(node, "value", True)
            if kind == "PrimitiveInt" and any(
                item.get("name") == "value" and item.get("link") is not None
                for item in node.get("inputs", [])
            ):
                set_widget(node, "value", TURBO_STEPS)
            if kind == "MarkdownNote" and node.get("title") == "Note: Model Links":
                info = ("MiniMax H3 FL2VA · INT8 ConvRot · 双 T4 张量并行\n"
                        "两个 GPU 分担同一个 DiT 的去噪；文本编码器与 VAE 使用 ComfyUI 显存管理。\n"
                        "已装入 4 步 Turbo LoRA、视频 VAE 和音频 VAE。\n"
                        "先用默认短片测试；图生视频请上传自己的图片。")
                node["widgets_values"] = [info]
                node["widgets_values_named"] = {"text": info}
    if loaders != 1:
        raise RuntimeError(f"H3 模板应含一个 DiT 加载器，实际找到 {loaders} 个。")
    return workflow


def enable_dual_vae_decode(workflow):
    video_vae = model_path(MANIFEST[2]).name
    for graph in iter_graphs(workflow):
        for node in graph["nodes"]:
            if node["type"] != "VAEDecode":
                continue
            # 使用同一个子图参数为 VAE Loader 和 GPU1 的解码器选择权重。
            public_input = next(item for item in graph["inputs"] if item["name"] == "vae_name")
            model_link = next(link for link in graph["links"] if link["id"] in public_input["linkIds"])
            link_id = max(workflow["last_link_id"], graph["state"]["lastLinkId"]) + 1
            graph["links"].append({
                **model_link, "id": link_id, "target_id": node["id"],
                "target_slot": len(node["inputs"]),
            })
            public_input["linkIds"].append(link_id)
            graph["state"]["lastLinkId"] = workflow["last_link_id"] = link_id
            node["inputs"].append({
                "name": "helper_vae_name", "type": "COMBO",
                "widget": {"name": "helper_vae_name"}, "link": link_id,
            })
            node.update(type=DUAL_VAE_NODE, title="H3 视频 VAE · 双 T4",
                        size=[300, 104], properties={"Node name for S&R": DUAL_VAE_NODE},
                        widgets_values=[video_vae, VAE_HELPER_DEVICE],
                        widgets_values_named={"helper_vae_name": video_vae,
                                              "helper_device": VAE_HELPER_DEVICE})
            return
    raise RuntimeError("H3 模板缺少视频 VAE 解码节点。")


def save_workflows(*, dual_vae=False):
    templates = json.loads(zlib.decompress(base64.b64decode(TEMPLATE_BUNDLE)))
    folder = ROOT / "user/default/workflows"
    folder.mkdir(parents=True, exist_ok=True)
    required = set()
    for name, template in templates.items():
        workflow = patch_workflow(template)
        suffix = "_VAE2" if dual_vae else ""
        if dual_vae:
            enable_dual_vae_decode(workflow)
        path = folder / f"MiniMax_H3_DualT4_TP_{name.upper()}{suffix}.json"
        path.write_text(json.dumps(workflow, ensure_ascii=False, indent=2), encoding="utf-8")
        print("工作流：", path, flush=True)
        subgraphs = {graph["id"] for graph in workflow.get("definitions", {}).get("subgraphs", [])}
        for graph in iter_graphs(workflow):
            required.update(node["type"] for node in graph["nodes"]
                            if node["type"] not in subgraphs | {"MarkdownNote", "Note", "Reroute"})
    return required


def write_comfy_entrypoint():
    path = ROOT / "main.py"
    source = path.read_text(encoding="utf-8")
    # Both hooks run in ComfyUI's prompt worker; new submissions stay in the queue.
    source, poll_hooks = re.subn(
        r"(?m)^([ \t]+)queue_item = q\.get\(timeout=timeout\)$",
        r"\1from kaggle_h3_memory import prompt_memory\n"
        r"\1queue_item = prompt_memory.next_item(q, timeout)",
        source,
    )
    source, release_hooks = re.subn(
        r"(?m)^([ \t]+)flags = q\.get_flags\(\)$",
        r"\1flags = q.get_flags()\n\1prompt_memory.after_iteration(q, e, flags)",
        source,
    )
    if (poll_hooks, release_hooks) != (1, 1):
        raise RuntimeError("ComfyUI 队列入口有变化，无法安装显存回收。")
    launcher = ROOT / "kaggle_h3_main.py"
    compile(source, str(launcher), "exec")
    runtime = MEMORY_SOURCE.lstrip()
    module = ROOT / "kaggle_h3_memory.py"
    compile(runtime, str(module), "exec")
    module.write_text(runtime, encoding="utf-8")
    launcher.write_text(source, encoding="utf-8")
    return launcher


def start_comfy(python):
    # 同一模型目录可供原版和 TP 版共用。JSON 也是 ComfyUI 可读取的 YAML。
    extra_paths = ROOT / "h3-model-paths.yaml"
    folders = {item["folder"] for item in MANIFEST}
    for folder in folders:
        (MODEL_DIR / folder).mkdir(parents=True, exist_ok=True)
    extra_paths.write_text(json.dumps({"h3_cache": {
        "base_path": str(MODEL_DIR.resolve()), **{folder: folder for folder in sorted(folders)},
    }}), encoding="utf-8")
    server_log = ROOT / "comfyui-h3-tp.log"
    launcher = write_comfy_entrypoint()
    command = [str(python), "-u", str(launcher), "--listen", "127.0.0.1", "--port", str(PORT),
               "--extra-model-paths-config", str(extra_paths), "--vram-headroom", "2",
               "--cache-none", "--preview-method", "none"]
    with server_log.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    TP_SERVICES["comfy"] = process
    deadline = time.monotonic() + 240
    while not ready():
        if process.poll() is not None:
            raise RuntimeError("ComfyUI 启动失败：\n" + tail(server_log))
        if time.monotonic() >= deadline:
            raise TimeoutError("ComfyUI 启动超时：\n" + tail(server_log))
        time.sleep(1)
    return server_log


def install_video_guide_node():
    folder = ROOT / "custom_nodes" / VIDEO_GUIDE_NODE
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "__init__.py").write_text(VIDEO_GUIDE_SOURCE.lstrip(), encoding="utf-8")


def choices_of(info, node, field):
    spec = info[node]["input"]["required"][field]
    if isinstance(spec[0], list):
        return spec[0]
    if len(spec) > 1 and isinstance(spec[1], dict):
        return spec[1].get("options")
    return None


def validate_nodes(required, server_log):
    info = request_json("/object_info", timeout=60)
    missing = required - info.keys()
    if missing:
        raise RuntimeError("缺少工作流节点：" + ", ".join(sorted(missing)) + "\n" + tail(server_log))
    clip_types = choices_of(info, "CLIPLoader", "type")
    if clip_types is not None and "minimax" not in clip_types:
        raise RuntimeError("CLIPLoader 没有 minimax 类型。")
    return info


def validate_model_choices(info):
    dit, text_encoder, video_vae, audio_vae, turbo = MANIFEST
    for node, argument, item in (
        (TP_NODE, "unet_name", dit),
        ("CLIPLoader", "clip_name", text_encoder),
        ("VAELoader", "vae_name", video_vae),
        ("VAELoader", "vae_name", audio_vae),
        ("LoraLoaderModelOnly", "lora_name", turbo),
    ):
        values = choices_of(info, node, argument)
        if values is not None and model_path(item).name not in values:
            raise RuntimeError(f"{node} 找不到 {model_path(item).name}，请检查 {MODEL_DIR}。")


def dual_vae_available(info, node, sample_input):
    fields = info.get(node, {}).get("input", {}).get("required", {})
    if not {sample_input, "vae", "helper_vae_name", "helper_device"} <= fields.keys():
        return False
    vaes = choices_of(info, node, "helper_vae_name")
    devices = choices_of(info, node, "helper_device")
    return ((vaes is None or model_path(MANIFEST[2]).name in vaes)
            and (devices is None or VAE_HELPER_DEVICE in devices))


def save_dual_vae_workflows(info):
    if not dual_vae_available(info, DUAL_VAE_NODE, "samples"):
        print("双卡视频解码的节点、权重或辅助设备不可用，已提供双卡 DiT 工作流。", flush=True)
        return False
    save_workflows(dual_vae=True)
    return True


def add_video_guide(workflow, info):
    graph, = workflow["definitions"]["subgraphs"]
    generator = next(node for node in workflow["nodes"] if node["type"] == graph["id"])
    workflow["id"] = str(uuid.uuid5(uuid.UUID(workflow["id"]), VIDEO_GUIDE_WORKFLOW))
    graph["id"] = generator["type"] = str(uuid.uuid5(uuid.UUID(graph["id"]), VIDEO_GUIDE_WORKFLOW))
    graph["name"] = generator["title"] = "MiniMax H3 · 双 T4 视频引导"

    def add_node(scope, kind, title, pos, inputs, outputs, widgets=None):
        workflow["last_node_id"] += 1
        node = {
            "id": workflow["last_node_id"], "type": kind, "title": title,
            "pos": pos, "size": [320, 180], "flags": {}, "order": len(scope["nodes"]), "mode": 0,
            "inputs": [{"name": name, "type": dtype, "link": None} for name, dtype in inputs],
            "outputs": [{"name": name, "type": dtype, "links": []} for name, dtype in outputs],
            "properties": {"Node name for S&R": kind},
        }
        if widgets:
            node["widgets_values"] = list(widgets.values())
            node["widgets_values_named"] = widgets
        scope["nodes"].append(node)
        return node

    def connect(scope, origin, origin_slot, target, target_slot):
        workflow["last_link_id"] += 1
        link_id = workflow["last_link_id"]
        port = origin["outputs"][origin_slot]
        port["links"].append(link_id)
        target["inputs"][target_slot]["link"] = link_id
        if scope is graph:
            graph["links"].append({
                "id": link_id, "origin_id": origin["id"], "origin_slot": origin_slot,
                "target_id": target["id"], "target_slot": target_slot, "type": port["type"],
            })
        else:
            workflow["links"].append([link_id, origin["id"], origin_slot,
                                      target["id"], target_slot, port["type"]])

    condition = next(node for node in graph["nodes"] if node["type"] == "MiniMaxH3ImageToVideo")
    guider = next(node for node in graph["nodes"] if node["type"] == "BasicGuider")
    links = {link["id"]: link for link in graph["links"]}
    video_vae_input = next(port for port in graph["inputs"] if port["name"] == "vae_name")
    model_link = links[video_vae_input["linkIds"][0]]
    video_vae = next(node for node in graph["nodes"] if node["id"] == model_link["target_id"])
    guide = add_node(
        graph, VIDEO_GUIDE_NODE, "H3 输入视频 VAE · 双 T4", [-850, 4530],
        [("positive", "CONDITIONING"), ("latent", "LATENT"), ("vae", "VAE"),
         ("image", "IMAGE"), ("helper_vae_name", "COMBO")],
        [("positive", "CONDITIONING")],
        {"helper_vae_name": model_path(MANIFEST[2]).name, "helper_device": VAE_HELPER_DEVICE},
    )
    guide["inputs"][4]["widget"] = {"name": "helper_vae_name"}

    guide_port = next(port for port in graph["inputs"] if port["name"] == "first_frame")
    image_link = links[guide_port["linkIds"][0]]
    condition["inputs"][image_link["target_slot"]]["link"] = None
    image_link.update(target_id=guide["id"], target_slot=3)
    guide["inputs"][3]["link"] = image_link["id"]
    guide_port["label"] = "引导视频帧"

    guider_slot = next(i for i, port in enumerate(guider["inputs"]) if port["name"] == "conditioning")
    positive_link = links[guider["inputs"][guider_slot]["link"]]
    positive_link.update(target_id=guide["id"], target_slot=0)
    guide["inputs"][0]["link"] = positive_link["id"]
    connect(graph, condition, 1, guide, 1)
    connect(graph, video_vae, 0, guide, 2)
    connect(graph, guide, 0, guider, guider_slot)
    workflow["last_link_id"] += 1
    helper_link_id = workflow["last_link_id"]
    graph["links"].append({**model_link, "id": helper_link_id,
                           "target_id": guide["id"], "target_slot": 4})
    video_vae_input["linkIds"].append(helper_link_id)
    guide["inputs"][4]["link"] = helper_link_id
    graph["state"].update(lastNodeId=workflow["last_node_id"], lastLinkId=helper_link_id)

    loader = add_node(workflow, "LoadVideo", "上传短视频（24 FPS）", [-1570, 4560],
                      [], [("VIDEO", "VIDEO")], {"file": "", "upload": "video"})
    video_info = info["GetVideoComponents"]
    outputs = list(zip(video_info["output_name"], video_info["output"]))
    frames = add_node(workflow, "GetVideoComponents", "读取引导视频帧", [-1200, 4560],
                      [("video", "VIDEO")], outputs)
    connect(workflow, loader, 0, frames, 0)
    root_guide_slot = next(i for i, port in enumerate(generator["inputs"]) if port["name"] == "first_frame")
    generator["inputs"][root_guide_slot]["label"] = guide_port["label"]
    connect(workflow, frames, video_info["output"].index("IMAGE"), generator, root_guide_slot)
    note = next(node for node in workflow["nodes"] if node.get("title") == "Note: Model Links")
    set_widget(note, "text",
               "双 T4 视频引导\n\n"
               "上传 24 FPS 的短视频，开头最多 22 帧作为生成条件。"
               "输入有 22 帧且生成时长够用时，视频 VAE 编码可用双卡。\n\n"
               "按提示词继续生成画面和声音。输出时长包含引导部分，默认 Turbo 4 步。")


def save_video_guide_workflow(info):
    required = {VIDEO_GUIDE_NODE, "MiniMaxH3AddGuide", "LoadVideo", "GetVideoComponents"}
    video = info.get("GetVideoComponents", {})
    output_types = video.get("output", [])
    if (not required <= info.keys() or not dual_vae_available(info, DUAL_VAE_ENCODE_NODE, "pixels")
            or "IMAGE" not in output_types or len(video.get("output_name", [])) != len(output_types)):
        print("未检测到兼容的视频引导或双卡编码节点，已提供双卡 DiT 与 VAE 解码工作流。", flush=True)
        return False
    folder = ROOT / "user/default/workflows"
    source = folder / "MiniMax_H3_DualT4_TP_T2V_VAE2.json"
    workflow = json.loads(source.read_text(encoding="utf-8"))
    add_video_guide(workflow, info)
    path = folder / f"{VIDEO_GUIDE_WORKFLOW}.json"
    path.write_text(json.dumps(workflow, ensure_ascii=False, indent=2), encoding="utf-8")
    print("工作流：", path, flush=True)
    return True


def open_tunnel():
    old_tunnel = TP_SERVICES.get("tunnel")
    previous = TP_SERVICES.get("tunnel_url")
    if old_tunnel is not None and old_tunnel.poll() is None and previous and previous[0] == LOCAL_URL:
        return previous[1]

    stop_owned("tunnel")
    binary = ROOT.parent / "cloudflared"
    if not binary.is_file():
        partial = binary.with_suffix(".h3tp-download")
        source = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
        with urllib.request.urlopen(source, timeout=120) as response, partial.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        with partial.open("rb") as handle:
            if handle.read(4) != b"\x7fELF":
                raise RuntimeError("cloudflared 下载内容不是 Linux ELF 文件。")
        partial.replace(binary)
    binary.chmod(0o755)
    tunnel_log = ROOT / "cloudflared-h3-tp.log"
    with tunnel_log.open("w", encoding="utf-8") as log:
        tunnel = subprocess.Popen([str(binary), "tunnel", "--url", LOCAL_URL, "--no-autoupdate"],
                                  stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    TP_SERVICES["tunnel"] = tunnel
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and tunnel.poll() is None:
        match = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", tail(tunnel_log))
        if match:
            TP_SERVICES["tunnel_url"] = LOCAL_URL, match[0]
            return match[0]
        time.sleep(0.5)
    stop_owned("tunnel")
    raise RuntimeError("隧道启动失败：\n" + tail(tunnel_log))


def show_tp_status():
    """查看双卡状态、显存回收及最近的 INT8 原始输出统计（限幅和 LoRA 前）。"""
    run("nvidia-smi", "--query-gpu=index,name,memory.used,utilization.gpu", "--format=csv")
    log_path = ROOT / "comfyui-h3-tp.log"
    markers = ("blocks sharded over", "LoRA side paths", "LoRA keys not applied",
               "H3 helper VAE decoder", "VAEDecodeH3DualGPU:",
               "H3 helper VAE encoder", "VAEEncodeH3DualGPU:", "[H3 video guide]",
               "[H3 memory]")
    if log_path.is_file():
        with log_path.open(encoding="utf-8", errors="replace") as log:
            messages = [line.strip() for line in log if any(marker in line for marker in markers)]
        print("\n".join(messages[-16:]) or "尚未看到分片日志，请先排队生成一个短片。")
        with log_path.open(encoding="utf-8", errors="replace") as log:
            stats = [line.strip() for line in log if "[H3 FIX]" in line]
        print("\n".join(stats[-4:]) or "尚无 [H3 FIX] 统计，请等待采样结束。")


def release_h3_memory():
    """队列空闲时手动请求卸载模型（正常情况下各阶段会自动释放）。"""
    queue = request_json("/queue")
    if queue["queue_running"] or queue["queue_pending"]:
        print("队列还有任务，请等生成完成。", flush=True)
        return
    request = urllib.request.Request(
        LOCAL_URL + "/free", data=b'{"unload_models":true,"free_memory":true}',
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=10):
        print("已请求回收内存，可执行 show_tp_status() 查看回收日志。", flush=True)


def stop_services():
    stop_owned("tunnel")
    stop_owned("comfy")
    print("此双 T4 脚本启动的服务已停止。", flush=True)


def check_disk():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    needed = remaining_download_bytes()
    free = shutil.disk_usage(MODEL_DIR).free
    print(f"模型合计 {sum(item['size'] for item in MANIFEST) / GIB:.2f} GiB；"
          f"待下载 {needed / GIB:.2f} GiB；可用 {free / GIB:.2f} GiB", flush=True)
    if free < needed + 3 * GIB:
        raise RuntimeError(f"{MODEL_DIR} 空间不足，待下载权重外还需预留 3 GiB。")


def main():
    print("1/5 检查双卡、端口和下载空间...", flush=True)
    process = TP_SERVICES.get("comfy")
    if process is not None and process.poll() is None:
        try:
            queue = request_json("/queue", timeout=5)
            busy = queue["queue_running"] or queue["queue_pending"]
        except Exception as exc:
            raise RuntimeError("无法确认 ComfyUI 队列空闲，已保留当前服务。") from exc
        if busy:
            raise RuntimeError("ComfyUI 正在生成或有排队任务，请等队列空闲后再运行。")
        stop_owned("comfy")
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", PORT)) == 0:
            raise RuntimeError(f"端口 {PORT} 已被其他服务占用，请换 PORT。")
    driver_major = find_gpu_driver()
    check_disk()

    print("2/5 安装 ComfyUI 和双 T4 分支，验证 INT8 CUDA 计算...", flush=True)
    ROOT.parent.mkdir(parents=True, exist_ok=True)
    clone_repo(COMFY_REPO, ROOT, tag=COMFY_TAG)
    install_tp_plugin(ROOT / "custom_nodes" / PLUGIN_FOLDER)
    install_video_guide_node()
    python = prepare_runtime(driver_major)

    print("3/5 启动 ComfyUI，检查 T2V / I2V 节点...", flush=True)
    required = save_workflows()
    try:
        server_log = start_comfy(python)
        validate_nodes(required, server_log)
        print("4/5 下载并校验 INT8 DiT、文本编码器、音视频 VAE 和 Turbo LoRA...", flush=True)
        check_disk()
        for item in MANIFEST:
            download_model(item)
        validate_tp_checkpoint(python)
        info = validate_nodes(required, server_log)
        validate_model_choices(info)
        dual_vae_ready = save_dual_vae_workflows(info)
        video_guide_ready = dual_vae_ready and save_video_guide_workflow(info)
    except BaseException:
        stop_owned("comfy")
        stop_owned("tunnel")
        raise

    print("5/5 ComfyUI 和双卡工作流已就绪。", flush=True)
    if START_TUNNEL:
        print("ComfyUI 访问网址：", open_tunnel(), flush=True)
    else:
        stop_owned("tunnel")
        print("ComfyUI 本地地址：", LOCAL_URL, flush=True)
    print("在 Workflows 打开 MiniMax_H3_DualT4_TP_T2V 或 MiniMax_H3_DualT4_TP_I2V。")
    if dual_vae_ready:
        print("双卡视频解码请选择 MiniMax_H3_DualT4_TP_T2V_VAE2 或 MiniMax_H3_DualT4_TP_I2V_VAE2。")
    if video_guide_ready:
        print(f"双卡视频编码请选择 {VIDEO_GUIDE_WORKFLOW}，上传 24 FPS 的短视频。")
    print("文本编码、VAE 编解码、DiT 去噪各阶段结束后会自动释放显存。")
    print("用默认参数生成第一条短片，再在 Notebook 执行 show_tp_status() 查看显存释放和 [H3 FIX] 峰值统计。")
    print("视频目录：", ROOT / "output/video")
    print("诊断日志：", server_log)


if __name__ == "__main__":
    main()
