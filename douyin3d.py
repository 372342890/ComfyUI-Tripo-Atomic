"""The existing Douyin3DGenerate node now uses Tripo Atomic directly."""
from __future__ import annotations

import hashlib
import json
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from .atomic_client import AtomicClient, AtomicError, download_glb, glb_url, tripo_options


def image_png(image):
    import numpy as np
    from PIL import Image
    if image is None or not hasattr(image, "detach"):
        raise AtomicError("image 必须连接 ComfyUI IMAGE。")
    array = image.detach().to(device="cpu").float().numpy()
    if array.ndim != 4 or array.shape[0] != 1 or array.shape[-1] not in (3, 4):
        raise AtomicError("当前节点只接受一张图片 [1,H,W,3|4]；批跑由平台逐组执行，不会丢弃额外图片。")
    if not np.isfinite(array).all():
        raise AtomicError("输入图片含非有限像素。")
    pixels = (np.clip(array[0], 0, 1) * 255).round().astype(np.uint8)
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, "PNG")
    return stream.getvalue()


class FaceCountFromText:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "text": ("STRING", {"default": "4500", "multiline": True}),
            "default_faces": ("INT", {"default": 4500, "min": 2000, "max": 1000000, "step": 100}),
        }}
    RETURN_TYPES = ("INT",)
    RETURN_NAMES = ("faces",)
    FUNCTION = "convert"
    CATEGORY = "Fang/3D"

    def convert(self, text, default_faces=4500):
        normalized = str(text or "").replace(",", "").replace("，", "")
        match = re.search(r"\d+", normalized)
        return (max(2000, min(1000000, int(match.group()) if match else int(default_faces))),)


class Douyin3DGenerate:
    _atomic_direct_20261216 = True

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "image": ("IMAGE",),
            "tenant_key": ("STRING", {"default": "", "multiline": False, "password": True,
                                     "tooltip": "Atomic 租户 Key；可留空使用服务器 AI_STUDIO_ATOMIC_TENANT_KEY。不要分享含 Key 的工作流。"}),
            "asset_name": ("STRING", {"default": "Atomic image-to-3D"}),
            "capability": (["tripo3d.model_gen"], {"default": "tripo3d.model_gen"}),
            "contract_version": (["1.0.0"], {"default": "1.0.0"}),
            "model_version": (["v3.1-20260211"], {"default": "v3.1-20260211"}),
            "geometry_quality": (["standard", "detailed"], {"default": "detailed"}),
            "texture_quality": (["standard", "detailed", "extreme", "fast"], {"default": "standard"}),
            "texture_size": ([2048, 0, 1024, 4096, 8192], {"default": 2048,
                             "tooltip": "下载后内嵌固有色验收规格，不作为 API 参数；0 为只检查内嵌。"}),
            "faces": ("INT", {"default": 4500, "min": 100, "max": 2000000, "step": 100,
                             "tooltip": "原面数分析输入；下发为 max_face_count。当前链路要求 4000–5000。"}),
            "generate_texture": ("BOOLEAN", {"default": True}),
            "enable_pbr": ("BOOLEAN", {"default": True}),
            "texture_version": (["v3.5-20260815", "v3.0-20250812", "v2.5-20250123"],
                                {"default": "v3.5-20260815"}),
            "delight": ("BOOLEAN", {"default": False, "tooltip": "去光照布尔项，要求贴图模型 v3.5；没有强弱档位。"}),
            "split_model": ("BOOLEAN", {"default": False, "tooltip": "对应 generate_parts；开启时须关闭贴图与 PBR。"}),
            "quad_remesh": ("BOOLEAN", {"default": False}),
            "orientation": (["default", "align_image"], {"default": "default"}),
            "texture_alignment": (["original_image", "geometry"], {"default": "original_image"}),
            "smart_low_poly": ("BOOLEAN", {"default": False}),
            "export_uv": ("BOOLEAN", {"default": True}),
            "auto_size": ("BOOLEAN", {"default": False}),
            "enable_image_autofix": ("BOOLEAN", {"default": False}),
            "enable_seed": ("BOOLEAN", {"default": False}),
            "geometry_seed": ("INT", {"default": 0, "min": 0, "max": 65535}),
            "texture_seed": ("INT", {"default": 0, "min": 0, "max": 65535}),
            "force_regenerate": ("BOOLEAN", {"default": False,
                                "tooltip": "终态后可开新任务；进行中/不明确状态始终恢复原 task_id。"}),
            "timeout_minutes": ("INT", {"default": 30, "min": 1, "max": 90}),
            "poll_seconds": ("INT", {"default": 10, "min": 2, "max": 60}),
        }}

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("saved_glb_path", "download_glb_url")
    FUNCTION = "generate"
    CATEGORY = "Fang/3D"
    OUTPUT_NODE = True
    DESCRIPTION = "官方 Atomic 直接上传、创建/查询 Tripo 任务并下载真实 GLB。保留原模型审核和 36 帧旋转接口。"

    @classmethod
    def IS_CHANGED(cls, **values):
        return float("nan") if values.get("force_regenerate") else None

    def generate(self, image, tenant_key="", asset_name="Atomic image-to-3D",
                 capability="tripo3d.model_gen", contract_version="1.0.0",
                 model_version="v3.1-20260211", geometry_quality="detailed",
                 texture_quality="standard", texture_size=2048, faces=4500,
                 generate_texture=True, enable_pbr=True, texture_version="v3.5-20260815",
                 delight=False, split_model=False, quad_remesh=False,
                 orientation="default", texture_alignment="original_image",
                 smart_low_poly=False, export_uv=True, auto_size=False,
                 enable_image_autofix=False, enable_seed=False, geometry_seed=0,
                 texture_seed=0, force_regenerate=False, timeout_minutes=30, poll_seconds=10):
        import folder_paths
        if (capability, contract_version, model_version) != ("tripo3d.model_gen", "1.0.0", "v3.1-20260211"):
            raise AtomicError("当前节点按文档锁定 Tripo v3.1 / Atomic 1.0.0。")
        options = tripo_options(
            faces=faces, geometry_quality=geometry_quality, texture_quality=texture_quality,
            generate_texture=generate_texture, enable_pbr=enable_pbr, texture_version=texture_version,
            delight=delight, split_model=split_model, quad_remesh=quad_remesh, orientation=orientation,
            texture_alignment=texture_alignment, smart_low_poly=smart_low_poly, export_uv=export_uv,
            auto_size=auto_size, enable_image_autofix=enable_image_autofix, enable_seed=enable_seed,
            geometry_seed=geometry_seed, texture_seed=texture_seed)
        output_root = Path(folder_paths.get_output_directory())
        client = AtomicClient(tenant_key, receipt_dir=output_root / "ai_studio_atomic" / "receipts")
        view = client.generate(image_png(image), options, asset_name,
                               timeout_seconds=int(timeout_minutes) * 60, poll_seconds=int(poll_seconds),
                               force_regenerate=force_regenerate)
        url = glb_url(view)
        prefix = re.sub(r"[^\w\-]+", "_", asset_name.strip())[:100] or "atomic"
        suffix = hashlib.sha256(view["task_id"].encode()).hexdigest()[:16]
        relative = "douyin3d/%s_atomic_%s.glb" % (prefix, suffix)
        report = download_glb(url, output_root / relative,
                              texture_size=int(texture_size) if generate_texture else 0)
        report.update(task_id=view["task_id"], capability=capability, contract_version=contract_version,
                      model_version=model_version, max_face_count=faces, atomic_status=view["status"],
                      rotation_verified=False)
        (output_root / relative).with_suffix(".atomic.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2))
        return {"ui": {"saved_glb_path": [relative], "download_glb_url": [url],
                       "local_download_url": ["/fang/download-model?model=" + quote(relative, safe="")],
                       "atomic_task_id": [view["task_id"]],
                       "atomic_status": [view["status"]],
                       "atomic_warnings": view.get("warnings") or []},
                "result": (relative, url)}
