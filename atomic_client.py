"""Direct AI Studio Atomic API client; no CLI, Cookie or assets API."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

API_BASE = "http://ai-studio-atomic.bytedance.net"
CAPABILITY = "tripo3d.model_gen"
CONTRACT_VERSION = "1.0.0"
MODEL_VERSION = "v3.1-20260211"
KEY_ENV = ("AI_STUDIO_ATOMIC_TENANT_KEY", "ATOMIC_TENANT_KEY", "AI_STUDIO_TENANT_KEY")
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
PENDING = {"DISPATCHING", "ACCEPTED", "RUNNING", "SUBMISSION_UNKNOWN", "QUERY_UNKNOWN"}


class AtomicError(RuntimeError):
    pass


def tenant_key(value=""):
    key = str(value or "").strip()
    if not key:
        key = next((os.environ[name].strip() for name in KEY_ENV if os.environ.get(name, "").strip()), "")
    if not key:
        raise AtomicError("请填写 Atomic tenant_key 或服务器环境 AI_STUDIO_ATOMIC_TENANT_KEY；Cookie 和 CLI 登录不能替代。")
    if any(c in key for c in "\r\n;") or key.lower().startswith(("cookie:", "bearer ")) or "AGW_CAS_SESSION=" in key:
        raise AtomicError("tenant_key 应填写租户 Key 本身，不能填写 Cookie 或完整鉴权头。")
    return key


def auth_headers(value=""):
    return {"Authorization": "Bearer " + tenant_key(value)}


def tripo_options(*, faces=4500, geometry_quality="detailed", texture_quality="standard",
                  generate_texture=True, enable_pbr=True, delight=False, split_model=False,
                  quad_remesh=False, enable_seed=False, geometry_seed=0, texture_seed=0,
                  texture_version="v3.5-20260815", orientation="default",
                  texture_alignment="original_image", smart_low_poly=False, export_uv=True,
                  auto_size=False, enable_image_autofix=False):
    if geometry_quality not in {"standard", "detailed"}:
        raise AtomicError("geometry_quality 必须为 standard 或 detailed。")
    if texture_quality not in {"standard", "detailed", "extreme", "fast"}:
        raise AtomicError("texture_quality 不符合 Tripo 1.0.0。")
    if texture_version not in {"v3.5-20260815", "v3.0-20250812", "v2.5-20250123"}:
        raise AtomicError("texture_version 不符合 Tripo 1.0.0。")
    maximum = 2_000_000 if geometry_quality == "detailed" else 1_500_000
    if isinstance(faces, bool) or int(faces) != faces or not 100 <= faces <= maximum:
        raise AtomicError("Tripo v3.1 面数不在合法范围。")
    if smart_low_poly and not 500 <= faces <= (10_000 if quad_remesh else 20_000):
        raise AtomicError("smart_low_poly 的面数预算不符合限制。")
    if enable_pbr and not generate_texture:
        raise AtomicError("enable_pbr=true 要求 generate_texture=true。")
    if split_model and (generate_texture or enable_pbr):
        raise AtomicError("generate_parts=true 要求关闭贴图和 PBR。")
    if orientation not in {"default", "align_image"} or texture_alignment not in {"original_image", "geometry"}:
        raise AtomicError("朝向或贴图对齐选项不符合 Tripo 1.0.0。")
    result = {
        "model_version": MODEL_VERSION, "geometry_quality": geometry_quality,
        "max_face_count": int(faces), "orientation": orientation,
        "enable_texture": bool(generate_texture), "enable_pbr": bool(enable_pbr),
        "enable_quad": bool(quad_remesh), "generate_parts": bool(split_model),
        "enable_seed": bool(enable_seed), "smart_low_poly": bool(smart_low_poly),
        "export_uv": bool(export_uv), "auto_size": bool(auto_size),
        "enable_image_autofix": bool(enable_image_autofix),
    }
    if enable_seed:
        for name, seed in (("model_seed", geometry_seed), ("texture_seed", texture_seed)):
            if isinstance(seed, bool) or int(seed) != seed or not 0 <= seed <= 65535:
                raise AtomicError(name + " 必须在 0–65535 之间。")
        result["model_seed"] = int(geometry_seed)
    if generate_texture and not split_model:
        # Even delight=false is a supplied delight field and requires v3.5.
        if (delight or texture_quality == "fast") and texture_version != "v3.5-20260815":
            raise AtomicError("delight 或 fast 要求 texture_version=v3.5-20260815。")
        result.update(texture_quality=texture_quality, texture_version=texture_version,
                      texture_alignment=texture_alignment)
        if texture_version == "v3.5-20260815":
            result["delight"] = bool(delight)
        if enable_seed:
            result["texture_seed"] = int(texture_seed)
    return result


def _url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise AtomicError("产物或输入 URL 无效。")
    parsed = urlparse(value)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise AtomicError("产物或输入 URL 必须为 HTTP(S) 地址。")
    return value


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _retry_delay(headers, attempt):
    value = headers.get("Retry-After") if headers else None
    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError):
                pass
    return min(2 ** attempt, 8)


class AtomicClient:
    def __init__(self, key="", *, receipt_dir=None, opener=None, sleep=time.sleep):
        self.key = tenant_key(key)
        self.headers = auth_headers(self.key)
        self.receipt_dir = Path(receipt_dir) if receipt_dir else Path.home() / ".cache" / "ba-atomic"
        self.opener = opener or build_opener(_NoRedirect()).open
        self.sleep = sleep
        self._capability = None

    def _redact(self, text):
        return str(text).replace(self.key, "[tenant_key]")

    def post(self, path, payload):
        if path not in {"/api/v1/capabilities/list", "/api/v1/files/upload",
                        "/api/v1/tasks/create", "/api/v1/tasks/get"}:
            raise AtomicError("不支持的 Atomic 接口。")
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        for attempt in range(3):
            request = Request(API_BASE + path, data=data,
                              headers={**self.headers, "Content-Type": "application/json",
                                       "Accept": "application/json"}, method="POST")
            try:
                with self.opener(request, timeout=120) as response:
                    result = json.loads(response.read().decode())
            except HTTPError as error:
                if error.code in (401, 403):
                    raise AtomicError("Atomic 租户鉴权失败或无当前能力权限（HTTP %s）。" % error.code) from None
                if error.code in (429, 500, 502, 503, 504) and attempt < 2:
                    self.sleep(_retry_delay(error.headers, attempt))
                    continue
                # Do not echo response bodies which may include supplied credentials.
                raise AtomicError("Atomic HTTP %s；保留回执，不自动另建任务。" % error.code) from None
            except (URLError, TimeoutError, ConnectionError) as error:
                if attempt < 2:
                    self.sleep(_retry_delay({}, attempt))
                    continue
                raise AtomicError("Atomic 连接失败；保留原幂等请求，稍后重试。") from None
            except (ValueError, UnicodeError):
                raise AtomicError("Atomic 响应不是有效 JSON；保留原幂等请求。") from None
            if not isinstance(result, dict):
                raise AtomicError("Atomic 响应应为对象。")
            base = result.get("base_resp")
            if not isinstance(base, dict) or base.get("code") not in (0, "0"):
                message = base.get("message", "") if isinstance(base, dict) else "缺少 base_resp"
                raise AtomicError("Atomic 接口未成功：" + self._redact(message)[:400])
            return result
        raise AtomicError("Atomic 接口重试次数已用完。")

    def upload(self, data, name):
        if not 1 <= len(data) <= 8 * 1024 * 1024:
            raise AtomicError("Atomic 上传图片必须为 1 byte–8 MiB；未修改原图片。")
        if not name or Path(name).name != name or "/" in name or "\\" in name:
            raise AtomicError("file_name 只能是普通文件名。")
        result = self.post("/api/v1/files/upload", {
            "file_name": name, "data_base64": base64.b64encode(data).decode("ascii")})
        if result.get("size_bytes") != len(data):
            raise AtomicError("上传响应的 size_bytes 与原图片不一致。")
        return _url(result.get("url"))

    def check_capability(self, params=None):
        if self._capability is None:
            result = self.post("/api/v1/capabilities/list", {})
            capabilities = result.get("capabilities")
            if not isinstance(capabilities, list):
                raise AtomicError("当前环境没有有效能力列表。")
            self._capability = next((c for c in capabilities if isinstance(c, dict)
                                     and c.get("kind") == CAPABILITY
                                     and c.get("version") == CONTRACT_VERSION), None)
            if not self._capability:
                raise AtomicError("目标环境未开放 tripo3d.model_gen / 1.0.0；不会切换到 CLI 契约。")
        if "image" not in (self._capability.get("modes") or []):
            raise AtomicError("目标 Tripo 契约未开放图片输入。")
        try:
            from jsonschema.validators import validator_for
            from jsonschema.exceptions import SchemaError
        except ImportError:
            raise AtomicError("需要安装 jsonschema 以核对目标环境的实时参数 Schema。") from None
        try:
            schema = json.loads(self._capability["schema"])
            if not isinstance(schema, dict) or not schema:
                raise ValueError("empty schema")
            validator_class = validator_for(schema)
            validator_class.check_schema(schema)
            validator = validator_class(schema)
            error = next(validator.iter_errors(params), None) if params is not None else None
        except (KeyError, TypeError, ValueError, SchemaError):
            raise AtomicError("目标环境返回的 Schema 无效，尚不能提交任务。") from None
        if error:
            raise AtomicError("参数未通过目标环境 Schema：" + self._redact(error.message)[:400])

    def _save(self, path, record):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".%s.tmp" % uuid.uuid4().hex)
        payload = self._redact(json.dumps(record, ensure_ascii=False, indent=2))
        with temporary.open("x", encoding="utf-8") as stream:
            os.chmod(temporary, 0o600)
            stream.write(payload)
        os.replace(temporary, path)

    @contextmanager
    def _locked(self, path):
        import fcntl
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(".lock").open("a") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def generate(self, image_bytes, options, asset_name, *, timeout_seconds=1800,
                 poll_seconds=10, force_regenerate=False):
        identity = json.dumps({"image_sha256": hashlib.sha256(image_bytes).hexdigest(),
                               "options": options, "asset_name": asset_name,
                               "capability": CAPABILITY, "version": CONTRACT_VERSION}, sort_keys=True)
        # Isolate receipts by tenant without persisting tenant credentials.
        digest = hashlib.sha256((hashlib.sha256(self.key.encode()).hexdigest() + identity).encode()).hexdigest()
        path = self.receipt_dir / (digest + ".json")
        with self._locked(path):
            record = json.loads(path.read_text()) if path.exists() else {}
            view = record.get("view") or {}
            if force_regenerate and view.get("status") in TERMINAL:
                record = {}
            if not record:
                record = {"idempotency_key": "ba-atomic:" + uuid.uuid4().hex, "identity": identity}
                self._save(path, record)
            if not record.get("request"):
                # Capability availability is checked before uploading.
                self.check_capability(None)
                image_url = self.upload(image_bytes, hashlib.sha256(image_bytes).hexdigest()[:20] + ".png")
                params = {"input": {"type": "image", "images": [{"url": image_url, "view": "front"}]},
                          "options": options}
                self.check_capability(params)
                record["request"] = {"idempotency_key": record["idempotency_key"],
                                     "capability": CAPABILITY, "contract_version": CONTRACT_VERSION,
                                     "params": params}
                self._save(path, record)
            else:
                self.check_capability(record["request"]["params"])
            if not record.get("task_id"):
                # Retry exactly the previously persisted body if submission was uncertain.
                view = self.post("/api/v1/tasks/create", record["request"])
                task_id = view.get("task_id")
                if not isinstance(task_id, str) or not task_id:
                    raise AtomicError("创建响应缺少 task_id；已保存原幂等请求。")
                record.update(task_id=task_id, view=view)
                self._save(path, record)
            deadline = time.monotonic() + timeout_seconds
            while True:
                view = record.get("view") or {}
                status = view.get("status")
                if status == "SUCCEEDED":
                    glb_url(view)
                    return view
                if status in {"FAILED", "CANCELLED"}:
                    raise AtomicError("Atomic 任务 %s 已%s：%s；重跑需明确启用 force_regenerate。" %
                                      (record["task_id"], status, self._redact(view.get("error", ""))[:400]))
                if status not in PENDING:
                    raise AtomicError("Atomic 任务状态未知；保留 task_id=%s，不另建任务。" % record["task_id"])
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AtomicError("Atomic 等待超时；task_id=%s，重试将查询原任务。" % record["task_id"])
                self.sleep(min(poll_seconds, remaining))
                view = self.post("/api/v1/tasks/get", {"task_id": record["task_id"]})
                if view.get("task_id") != record["task_id"]:
                    raise AtomicError("查询响应的 task_id 不匹配。")
                record["view"] = view
                self._save(path, record)


def glb_url(view):
    if view.get("status") != "SUCCEEDED":
        raise AtomicError("只有 SUCCEEDED 才能读取成功产物。")
    artifacts = view.get("artifacts") or []
    if not isinstance(artifacts, list):
        raise AtomicError("Atomic artifacts 应为数组。")
    for artifact in artifacts:
        if isinstance(artifact, dict) and str(artifact.get("format", "")).lower().lstrip(".") == "glb" and artifact.get("url"):
            return _url(artifact["url"])
    outputs = view.get("outputs")
    if isinstance(outputs, str) and outputs:
        try:
            outputs = json.loads(outputs)
        except ValueError:
            raise AtomicError("成功响应缺少 GLB 且 outputs 不是有效 JSON。") from None
    if isinstance(outputs, dict):
        for name in ("glb_url", "download_glb_url", "model_url", "modelUrl"):
            if outputs.get(name):
                return _url(outputs[name])
    raise AtomicError("Atomic 已成功，但响应没有可下载的 GLB；不会返回空模型。")


def inspect_glb(path, *, texture_size=0):
    from PIL import Image
    raw = Path(path).read_bytes()
    if len(raw) < 20:
        raise AtomicError("GLB 数据不完整。")
    magic, version, length = struct.unpack_from("<4sII", raw)
    if magic != b"glTF" or version != 2 or length != len(raw):
        raise AtomicError("下载文件不是完整 GLB 2.0。")
    position, document, binary = 12, None, None
    while position < length:
        if position + 8 > length:
            raise AtomicError("GLB chunk 头不完整。")
        size, kind = struct.unpack_from("<II", raw, position)
        position += 8
        if size % 4 or position + size > length:
            raise AtomicError("GLB chunk 长度无效。")
        chunk = raw[position:position + size]
        if kind == 0x4E4F534A and document is None:
            try:
                document = json.loads(chunk.decode())
            except (ValueError, UnicodeError):
                raise AtomicError("GLB JSON 无效。") from None
        elif kind == 0x004E4942:
            binary = chunk
        position += size
    if not isinstance(document, dict) or not document.get("meshes") or binary is None:
        raise AtomicError("GLB 缺少网格或内嵌 BIN 数据。")
    if any(b.get("uri") for b in document.get("buffers", [])):
        raise AtomicError("GLB 含外部 buffer，不能作为独立模型。")
    dimensions = []
    for material in document.get("materials") or []:
        texture = (material.get("pbrMetallicRoughness") or {}).get("baseColorTexture")
        if texture is None:
            continue
        try:
            index = texture["index"]
            source = document["textures"][index]["source"]
            image = document["images"][source]
            if "uri" in image:
                raise AtomicError("GLB 固有色贴图未内嵌。")
            buffer_view = document["bufferViews"][image["bufferView"]]
            if buffer_view.get("buffer", 0) != 0:
                raise AtomicError("GLB 固有色贴图 buffer 不支持。")
            offset, size = buffer_view.get("byteOffset", 0), buffer_view["byteLength"]
            if offset < 0 or size < 1 or offset + size > len(binary):
                raise AtomicError("GLB 贴图数据越界。")
            with Image.open(BytesIO(binary[offset:offset + size])) as pixels:
                pixels.load()
                dimensions.append(list(pixels.size))
        except (KeyError, IndexError, TypeError, OSError, ValueError):
            raise AtomicError("无法读取 GLB 内嵌固有色贴图。") from None
    if texture_size and (not dimensions or any(size != [texture_size, texture_size] for size in dimensions)):
        raise AtomicError("GLB 内嵌固有色不是要求的 %s×%s；接口没有独立分辨率字段，不自动改贴图。" %
                          (texture_size, texture_size))
    return {"glb_version": version, "size_bytes": length, "mesh_count": len(document["meshes"]),
            "basecolor_dimensions": dimensions, "embedded": True}


def download_glb(url, target, *, texture_size=0):
    url = _url(url)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".%s.part" % uuid.uuid4().hex)
    try:
        # Artifact URLs are supplied by the API; tenant authentication is never forwarded.
        with urlopen(Request(url, headers={"Accept": "application/octet-stream"}), timeout=120) as response, temporary.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        report = inspect_glb(temporary, texture_size=texture_size)
        os.replace(temporary, target)
    except (HTTPError, URLError, OSError):
        raise AtomicError("GLB 下载失败；Atomic 回执已保留，下次复用同一任务。") from None
    finally:
        temporary.unlink(missing_ok=True)
    return report
