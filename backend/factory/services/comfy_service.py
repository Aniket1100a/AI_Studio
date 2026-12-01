"""Phase 2: image backends. ComfyUI (local RTX 4050) is primary; Gemini image and a placeholder are fallbacks."""
from __future__ import annotations

import copy
import json
import os
import random
import time
from pathlib import Path

import requests
from django.conf import settings

COMFY_URL = os.getenv("COMFY_URL", "http://127.0.0.1:8188")
NEGATIVE = (
    "realistic, 3d render, photorealistic, cinematic, shading, gradients, shadows, human skin, detailed face, "
    "text, letters, words, writing, captions, watermark, signature, logo, photo, blurry, extra limbs, deformed hands"
)


class ImageError(RuntimeError):
    pass


class ComfyBackend:
    """Fills the saved API-format workflow (comfy_workflows/sdxl_lightning_pb.json) by node title."""
    name = "comfy"

    def __init__(self, url=COMFY_URL, workflow_path=None, timeout=240):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.workflow = json.loads(Path(workflow_path or settings.COMFY_WORKFLOW).read_text(encoding="utf-8"))

    def _node(self, wf, title):
        for nid, n in wf.items():
            if n.get("_meta", {}).get("title") == title:
                return nid, n
        raise ImageError(f"Workflow node titled {title!r} not found. Keep the node titles when re-exporting.")

    def _build(self, prompt, negative, w, h, seed):
        wf = copy.deepcopy(self.workflow)
        _, n = self._node(wf, "POSITIVE"); n["inputs"]["text"] = prompt
        _, n = self._node(wf, "NEGATIVE"); n["inputs"]["text"] = negative
        _, n = self._node(wf, "LATENT"); n["inputs"].update(width=w, height=h)
        _, n = self._node(wf, "SAMPLER"); n["inputs"]["seed"] = seed
        if os.getenv("PB_CKPT"):
            self._node(wf, "CHECKPOINT")[1]["inputs"]["ckpt_name"] = os.environ["PB_CKPT"]
        lora_id, lora = self._node(wf, "LORA")
        if "PB_LORA" in os.environ and not os.environ["PB_LORA"]:
            # No LoRA trained yet: bypass the loader so the base model is used directly.
            ck_id, _ = self._node(wf, "CHECKPOINT")
            for node in wf.values():
                for k, v in node.get("inputs", {}).items():
                    if isinstance(v, list) and v and v[0] == lora_id:
                        node["inputs"][k] = [ck_id, 0 if v[1] == 0 else 1]
            del wf[lora_id]
        elif os.getenv("PB_LORA"):
            lora["inputs"]["lora_name"] = os.environ["PB_LORA"]
        return wf

    def generate(self, prompt, negative, w, h, seed, out_path, refs=None):
        wf = self._build(prompt, negative or NEGATIVE, w, h, seed)
        try:
            r = requests.post(f"{self.url}/prompt", json={"prompt": wf}, timeout=30)
            r.raise_for_status()
        except requests.RequestException as e:
            detail = getattr(getattr(e, "response", None), "text", "")[:400]
            raise ImageError(f"ComfyUI request failed ({self.url}): {e} {detail}") from e
        pid = r.json()["prompt_id"]
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            hist = requests.get(f"{self.url}/history/{pid}", timeout=30).json()
            if pid in hist:
                outs = hist[pid].get("outputs", {})
                imgs = [i for o in outs.values() for i in o.get("images", [])]
                if not imgs:
                    raise ImageError(f"ComfyUI finished without images: {hist[pid].get('status')}")
                i = imgs[0]
                img = requests.get(f"{self.url}/view", params={
                    "filename": i["filename"], "subfolder": i.get("subfolder", ""), "type": i.get("type", "output")},
                    timeout=60)
                img.raise_for_status()
                Path(out_path).write_bytes(img.content)
                return out_path
            time.sleep(0.5)
        raise ImageError("ComfyUI timed out.")


class GeminiImageBackend:
    """Optional fallback. Free-tier image quota is small and it does not use your LoRA, so the
    locked look relies on the text description alone. Untested against a live key."""
    name = "gemini"

    def __init__(self, model=None):
        from google import genai
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        self.model = model or os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")

    def generate(self, prompt, negative, w, h, seed, out_path, refs=None):
        from PIL import Image
        ratio = "vertical 9:16" if h > w * 1.5 else "wide 16:9" if w > h * 1.5 else "4:5 portrait" if h > w else "square"
        # Reference crops of the locked cast go in as images so the model copies the exact designs.
        imgs = [Image.open(r) for r in (refs or [])[:3]]
        guide = "Draw the characters exactly as in the reference images, same outfits and proportions. " if imgs else ""
        resp = self.client.models.generate_content(
            model=self.model, contents=[*imgs, f"{guide}{prompt}. Composition: {ratio}. No text or lettering anywhere."])
        for part in resp.candidates[0].content.parts:
            if getattr(part, "inline_data", None):
                Path(out_path).write_bytes(part.inline_data.data)
                return out_path
        raise ImageError("Gemini returned no image.")


class CloudflareImageBackend:
    """Cloudflare Workers AI image generation using the Flux-1-schnell model (or any @cf/* model)."""
    name = "cloudflare"

    def __init__(self):
        self.account_id = os.environ["CLOUDFLARE_ACCOUNT_ID"]
        self.api_token = os.environ["CLOUDFLARE_API_TOKEN"]
        self.model = os.getenv("IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{self.account_id}/ai/run/{self.model}"

    def generate(self, prompt, negative, w, h, seed, out_path, refs=None):
        headers = {"Authorization": f"Bearer {self.api_token}"}
        payload = {"prompt": prompt}
        try:
            r = requests.post(self.url, json=payload, headers=headers, timeout=120)
            r.raise_for_status()
        except requests.RequestException as e:
            detail = getattr(getattr(e, "response", None), "text", "")[:400]
            raise ImageError(f"Cloudflare AI request failed: {e} {detail}") from e
        # Cloudflare returns the image as raw bytes (image/png) directly
        content_type = r.headers.get("content-type", "")
        if "image" in content_type:
            Path(out_path).write_bytes(r.content)
            return out_path
        # Some model responses wrap the image in JSON as base64
        try:
            data = r.json()
            if data.get("success") and data.get("result", {}).get("image"):
                import base64
                Path(out_path).write_bytes(base64.b64decode(data["result"]["image"]))
                return out_path
        except Exception:
            pass
        raise ImageError(f"Cloudflare AI returned unexpected response: {r.text[:300]}")


class PlaceholderBackend:
    """No GPU, no network: parchment frame with a stick figure. For testing the pipeline and UI."""
    name = "placeholder"

    def generate(self, prompt, negative, w, h, seed, out_path, refs=None):
        from PIL import Image, ImageDraw
        rnd = random.Random(seed)
        img = Image.new("RGB", (w, h))
        d = ImageDraw.Draw(img)
        base = (224 + rnd.randint(-12, 8), 198 + rnd.randint(-12, 8), 150 + rnd.randint(-12, 8))
        for y in range(h):
            s = int(30 * y / h)
            d.line([(0, y), (w, y)], fill=(base[0] - s, base[1] - s, base[2] - s))
        u = min(w, h) / 10
        cx, cy = w // 2 + rnd.randint(-int(u), int(u)), h // 2
        lw = max(4, int(u / 8))
        d.ellipse([cx - u / 2, cy - 2.4 * u, cx + u / 2, cy - 1.4 * u], outline="black", width=lw, fill=(242, 222, 182))
        for a, b in [((cx, cy - 1.4 * u), (cx, cy + 0.5 * u)), ((cx, cy - u), (cx - u, cy)), ((cx, cy - u), (cx + u, cy - 0.2 * u)),
                     ((cx, cy + 0.5 * u), (cx - 0.6 * u, cy + 2 * u)), ((cx, cy + 0.5 * u), (cx + 0.6 * u, cy + 2 * u))]:
            d.line([a, b], fill="black", width=lw)
        d.text((20, 20), "PLACEHOLDER", fill=(80, 50, 20))
        img.save(out_path)
        return out_path


def get_backend(name: str):
    return {"comfy": ComfyBackend, "gemini": GeminiImageBackend, "cloudflare": CloudflareImageBackend, "placeholder": PlaceholderBackend}[name]()


def comfy_online(url=COMFY_URL) -> bool:
    try:
        return requests.get(f"{url}/system_stats", timeout=2).ok
    except requests.RequestException:
        return False
