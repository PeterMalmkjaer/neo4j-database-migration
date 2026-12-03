"""Mathpix PDF → MMD (v3 API). No-op when keys missing."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from neo4j_control.ic_papers.settings import IcPapersSettings, load_ic_settings


class MathpixError(RuntimeError):
    pass


def pdf_to_mmd(pdf_path: Path, settings: IcPapersSettings | None = None, *, timeout_s: float = 300) -> str:
    settings = settings or load_ic_settings()
    if not settings.mathpix_configured:
        raise MathpixError("MATHPIX_APP_ID and MATHPIX_APP_KEY not configured")

    pdf_bytes = Path(pdf_path).read_bytes()
    boundary = "----neo4jcontrol"
    body_parts = [
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="file"; filename="document.pdf"\r\n',
        b"Content-Type: application/pdf\r\n\r\n",
        pdf_bytes,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    body = b"".join(body_parts)
    headers = {
        "app_id": settings.mathpix_app_id,
        "app_key": settings.mathpix_app_key,
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    }
    req = urllib.request.Request(
        "https://api.mathpix.com/v3/pdf",
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            upload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, OSError) as exc:
        raise MathpixError(str(exc)) from exc

    pdf_id = upload.get("pdf_id")
    if not pdf_id:
        raise MathpixError("Mathpix response missing pdf_id")

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status_req = urllib.request.Request(
            f"https://api.mathpix.com/v3/pdf/{pdf_id}",
            headers={
                "app_id": settings.mathpix_app_id,
                "app_key": settings.mathpix_app_key,
            },
        )
        with urllib.request.urlopen(status_req, timeout=30) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        if status.get("status") == "completed":
            mmd_url = status.get("mmd")
            if not mmd_url:
                raise MathpixError("Mathpix completed but no mmd URL")
            mmd_req = urllib.request.Request(mmd_url)
            with urllib.request.urlopen(mmd_req, timeout=60) as mmd_resp:
                return mmd_resp.read().decode("utf-8")
        if status.get("status") == "error":
            raise MathpixError(status.get("error", "Mathpix conversion failed"))
        time.sleep(2.0)
    raise MathpixError("Mathpix conversion timed out")