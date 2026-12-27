#!/usr/bin/env python3
"""One-command setup helper for wincu-live: downloads llama.cpp Vulkan + Holo-3.1-0.8B local sniper GGUFs."""

from __future__ import annotations

import argparse
import io
from pathlib import Path
import sys
import zipfile

import httpx
from huggingface_hub import hf_hub_download

from wincu.turbo import gemini_live, opencode_planner

ROOT = Path(__file__).resolve().parent
RUNTIME_DIR = ROOT / "runtime" / "llama-vulkan"
WHISPER_RUNTIME_DIR = ROOT / "runtime" / "whisper-vulkan"
MODELS_DIR = ROOT / "models"


def download_llama_vulkan(force: bool = False) -> Path:
    exe = RUNTIME_DIR / "llama-server.exe"
    if exe.exists() and not force:
        print(f"[OK] llama-server.exe already present: {exe}")
        return exe

    print("[1/2] Fetching latest Windows Vulkan release from ggml-org/llama.cpp ...")
    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        rel = client.get("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=8")
        rel.raise_for_status()
        releases = rel.json()
        match = None
        for r in releases:
            for a in r.get("assets", []):
                if "win-vulkan-x64.zip" in a.get("name", "").lower():
                    match = a
                    break
            if match:
                break
        if not match:
            raise RuntimeError("Could not find win-vulkan-x64.zip in recent llama.cpp releases.")

        url = match["browser_download_url"]
        print(f"      Downloading {match['name']} ({match.get('size', 0) / (1024 * 1024):.1f} MB) ...")
        data = client.get(url)
        data.raise_for_status()

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data.content)) as zf:
        zf.extractall(RUNTIME_DIR)

    if not exe.exists():
        # Handle archives that wrap files inside a nested subfolder
        found = next(RUNTIME_DIR.rglob("llama-server.exe"), None)
        if found:
            for item in found.parent.iterdir():
                target = RUNTIME_DIR / item.name
                if not target.exists():
                    item.rename(target)
    if not exe.exists():
        raise FileNotFoundError(f"llama-server.exe not found after extracting to {RUNTIME_DIR}")
    print(f"[OK] Installed Vulkan runtime: {exe}")
    return exe


def download_holo(size: str) -> None:
    if size == "0.8B":
        repo_id = "mradermacher/Holo-3.1-0.8B-GGUF"
        files = ["Holo-3.1-0.8B.Q8_0.gguf", "Holo-3.1-0.8B.mmproj-Q8_0.gguf"]
        out_dir = MODELS_DIR / "Holo-3.1-0.8B"
    elif size == "4B":
        repo_id = "mradermacher/Holo-3.1-4B-GGUF"
        files = ["Holo-3.1-4B.Q4_K_M.gguf", "Holo-3.1-4B.mmproj-Q8_0.gguf"]
        out_dir = MODELS_DIR / "Holo-3.1-4B"
    else:
        raise ValueError(f"Unsupported model size: {size}")

    out_dir.mkdir(parents=True, exist_ok=True)
    for fname in files:
        dst = out_dir / fname
        if dst.exists():
            print(f"[OK] Already downloaded: {dst.name}")
            continue
        print(f"[DL] {repo_id} -> {fname} ...")
        hf_hub_download(repo_id=repo_id, filename=fname, local_dir=str(out_dir))
        print(f"[OK] Saved: {dst}")


def download_whisper_vulkan(force: bool = False) -> Path:
    """Download prebuilt Windows Vulkan whisper.cpp (whisper-server.exe / whisper-cli.exe) + large-v3-turbo-q5_0 (~574 MB)."""
    srv = WHISPER_RUNTIME_DIR / "whisper-server.exe"
    cli = WHISPER_RUNTIME_DIR / "whisper-cli.exe"
    if (srv.exists() or cli.exists()) and not force:
        print(f"[OK] Vulkan whisper.cpp already present: {WHISPER_RUNTIME_DIR}")
    else:
        print("[STT] Fetching Windows Vulkan whisper.cpp binaries ...")
        with httpx.Client(timeout=120.0, follow_redirects=True) as client:
            rel = client.get("https://api.github.com/repos/jerryshell/whisper.cpp-windows-vulkan-bin/releases/latest")
            rel.raise_for_status()
            match = next((a for a in rel.json().get("assets", []) if a.get("name", "").endswith(".zip")), None)
            if not match:
                raise RuntimeError("No .zip asset found in jerryshell/whisper.cpp-windows-vulkan-bin")
            data = client.get(match["browser_download_url"])
            data.raise_for_status()
        WHISPER_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data.content)) as zf:
            zf.extractall(WHISPER_RUNTIME_DIR)
        for item in list(WHISPER_RUNTIME_DIR.rglob("*.exe")) + list(WHISPER_RUNTIME_DIR.rglob("*.dll")):
            if item.parent != WHISPER_RUNTIME_DIR and not (WHISPER_RUNTIME_DIR / item.name).exists():
                item.rename(WHISPER_RUNTIME_DIR / item.name)
        print(f"[OK] Installed Vulkan whisper.cpp: {WHISPER_RUNTIME_DIR}")

    wdir = MODELS_DIR / "whisper"
    wdir.mkdir(parents=True, exist_ok=True)
    mfile = wdir / "ggml-large-v3-turbo-q8_0.bin"
    if mfile.exists():
        print(f"[OK] Already downloaded: {mfile.name}")
    else:
        print("[DL] ggerganov/whisper.cpp -> ggml-large-v3-turbo-q8_0.bin (~874 MB, 8-bit precision) ...")
        hf_hub_download(repo_id="ggerganov/whisper.cpp", filename="ggml-large-v3-turbo-q8_0.bin", local_dir=str(wdir))
        print(f"[OK] Saved: {mfile}")
    return mfile


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Download local Vulkan runtime, Whisper large-v3-turbo Vulkan STT & Holo-3.1 GGUF models for wincu-live.")
    ap.add_argument("--with-4b", action="store_true", help="Also download Holo-3.1-4B Q4_K_M (~3.3 GB) for offline local mode")
    ap.add_argument("--skip-whisper", action="store_true", help="Skip downloading local Vulkan Whisper large-v3-turbo STT (~574 MB)")
    ap.add_argument("--skip-runtime", action="store_true", help="Skip downloading llama.cpp Vulkan binaries")
    ap.add_argument("--force-runtime", action="store_true", help="Re-download Vulkan binaries")
    args = ap.parse_args(argv)

    if not args.skip_runtime:
        download_llama_vulkan(force=args.force_runtime)
    download_holo("0.8B")
    if args.with_4b:
        download_holo("4B")
    if not args.skip_whisper:
        download_whisper_vulkan(force=args.force_runtime)

    g_env = gemini_live.ensure_gemini_env_template()
    o_env = opencode_planner.ensure_env_template()
    print("\n[DONE] Setup complete!")
    print(f"  1) Add GEMINI_API_KEY to:    {g_env}")
    print(f"  2) Optional (run_task):      {o_env}")
    print("  3) Launch floating dock:     skydive.cmd")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
