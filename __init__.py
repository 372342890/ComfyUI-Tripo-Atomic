from .douyin3d import Douyin3DGenerate, FaceCountFromText
from .turntable_gif import GLBTurntableGIF
from .model_audit_nodes import BAMidFarModelAudit

NODE_CLASS_MAPPINGS = {
    "Douyin3DGenerate": Douyin3DGenerate,
    "TripoAtomic3DGenerate": Douyin3DGenerate,
    "FaceCountFromText": FaceCountFromText,
    "GLBTurntableGIF": GLBTurntableGIF,
    "BAMidFarModelAudit": BAMidFarModelAudit,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "Douyin3DGenerate": "Tripo3D 图生模型 · Atomic 直接接口",
    "TripoAtomic3DGenerate": "Tripo3D 图生模型 · Atomic 1.0.0",
    "FaceCountFromText": "Face Count From Text / 原始文本转面数",
    "GLBTurntableGIF": "模型36帧旋转（原版）",
    "BAMidFarModelAudit": "模型缩放与GLB下载（原版）",
}

# ByteArtist also keeps a directory of plugin paths. Register the alias there
# so refreshing its node catalog renders editable controls, rather than a
# missing-node placeholder. Standard ComfyUI does not provide this module.
try:
    from pathlib import Path
    from lib.comfy_patch.load_nodes_patch import NODE_CLASS_PATH_MAPPINGS
except ImportError:
    pass
else:
    NODE_CLASS_PATH_MAPPINGS["TripoAtomic3DGenerate"] = (
        NODE_CLASS_PATH_MAPPINGS.get("Douyin3DGenerate")
        or str(Path(__file__).resolve().parent)
    )
