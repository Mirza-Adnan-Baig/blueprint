"""
Puts your own logo into Open WebUI (browser tab icon, login page, splash
screen, sidebar), and shows the time of every chat message all the time
(Open WebUI shows it only while the mouse is over the message).

  .venv/bin/python scripts/apply_branding.py              use ~/blueprint-branding/logo.png
  .venv/bin/python scripts/apply_branding.py --restore    back to Open WebUI's own logo and look

You never need to run this by hand: scripts/setup_mac.sh runs it after
every install or update of Open WebUI. Just put your logo at
~/blueprint-branding/logo.png (a square PNG, at least 512 x 512 pixels,
transparent background works best). That folder is outside the repo, so
the logo never goes to GitHub. WEBUI.md, section "Logo and name".

Why it lasts: Open WebUI copies its logo files from its own package folder
into place on every start. This script replaces them in that package
folder, so every restart keeps your logo. Only an update replaces the
package folder, and the setup script re-applies the logo after an update.

The message times: Open WebUI loads static/custom.css on every page and
ships it empty. One rule there keeps the times visible; the copy and edit
buttons still appear on hover as before. Like the logo, it is put back
after every update by the setup script.

Allowed by Open WebUI's license for deployments with at most 50 users in
any 30-day period (https://docs.openwebui.com/license).
"""

from __future__ import annotations

import argparse
import base64
import io
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

HOME = Path.home()
DEFAULT_LOGO = HOME / "blueprint-branding" / "logo.png"
NAMES = {
    "favicon.png", "favicon-96x96.png", "apple-touch-icon.png", "logo.png", "splash.png", "splash-dark.png",
    "web-app-manifest-192x192.png", "web-app-manifest-512x512.png", "favicon.ico", "favicon.svg",
}


CSS_START = "/* blueprint: message times always visible */"
CSS_END = "/* blueprint: end */"
CSS_RULES = "time.hover-reveal { opacity: 1 !important; pointer-events: auto !important; }"


def css_files(package: Path) -> list[Path]:
    folders = (package / "frontend" / "static", package / "static")
    return [folder / "custom.css" for folder in folders if folder.is_dir()]


def _without_block(text: str) -> str:
    if CSS_START in text and CSS_END in text:
        before, rest = text.split(CSS_START, 1)
        text = before.rstrip("\n") + rest.split(CSS_END, 1)[1]
    return text.strip("\n")


def apply_css(package: Path) -> int:
    """Our rule into Open WebUI's custom.css, once, next to anything else in it."""
    changed = 0
    for target in css_files(package):
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        kept = _without_block(current)
        ours = f"{CSS_START}\n{CSS_RULES}\n{CSS_END}\n"
        wanted = f"{kept}\n\n{ours}" if kept else ours
        if wanted != current:
            target.write_text(wanted, encoding="utf-8")
            changed += 1
    return changed


def remove_css(package: Path) -> None:
    for target in css_files(package):
        if target.exists():
            kept = _without_block(target.read_text(encoding="utf-8"))
            target.write_text(kept + "\n" if kept else "", encoding="utf-8")


def find_package() -> Path | None:
    python = HOME / ".local" / "share" / "uv" / "tools" / "open-webui" / "bin" / "python"
    if python.exists():
        out = subprocess.run(
            [str(python), "-c", "import importlib.util,os;print(os.path.dirname(importlib.util.find_spec('open_webui').origin))"],
            capture_output=True, text=True,
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    found = sorted((HOME / ".local" / "share" / "uv" / "tools" / "open-webui").glob("lib/python3*/site-packages/open_webui"))
    return found[-1] if found else None


def targets(package: Path) -> list[Path]:
    files = []
    for folder in (package / "frontend", package / "frontend" / "static", package / "static"):
        if folder.is_dir():
            files += [f for f in folder.iterdir() if f.name in NAMES and f.is_file()]
    return files


def square(logo: Image.Image, size: int) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    copy = logo.copy()
    copy.thumbnail((size, size), Image.LANCZOS)
    canvas.paste(copy, ((size - copy.width) // 2, (size - copy.height) // 2), copy)
    return canvas


def render(logo: Image.Image, target: Path) -> bytes:
    buffer = io.BytesIO()
    if target.suffix == ".ico":
        square(logo, 64).save(buffer, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    elif target.suffix == ".svg":
        png = io.BytesIO()
        square(logo, 256).save(png, format="PNG")
        data = base64.b64encode(png.getvalue()).decode()
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="256" height="256" '
            f'viewBox="0 0 256 256"><image width="256" height="256" xlink:href="data:image/png;base64,{data}"/></svg>'
        ).encode()
    else:
        with Image.open(target) as original:
            width, height = original.size
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        side = min(width, height)
        inner = square(logo, side)
        canvas.paste(inner, ((width - side) // 2, (height - side) // 2), inner)
        canvas.save(buffer, format="PNG")
    return buffer.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--logo", type=Path, default=DEFAULT_LOGO)
    parser.add_argument("--package", type=Path, help="Open WebUI package folder (found automatically)")
    parser.add_argument("--restore", action="store_true", help="put Open WebUI's own logo back")
    args = parser.parse_args()

    package = args.package or find_package()
    if not package or not package.is_dir():
        print("Open WebUI is not installed yet, logo not applied.")
        return 0
    backup = package / ".branding-original"

    if args.restore:
        try:
            remove_css(package)
        except OSError as e:
            print(f"NOTE: the message-time rule could not be removed ({e}).")
        if not backup.is_dir():
            print("Nothing to restore: Open WebUI already shows its own logo.")
            return 0
        for saved in backup.rglob("*"):
            if saved.is_file():
                target = package / saved.relative_to(backup)
                shutil.copyfile(saved, target)
        shutil.rmtree(backup)
        print("Open WebUI's own logo is back. Restart Open WebUI to see it (SETUP.md, maintenance).")
        return 0

    try:
        apply_css(package)
        print("Message times are shown all the time (after the next Open WebUI restart and a browser reload).")
    except OSError as e:
        print(f"NOTE: the message times could not be set ({e}). Open WebUI works anyway.")

    if not args.logo.is_file():
        print(f"No logo at {args.logo}: Open WebUI keeps its own logo.")
        return 0
    try:
        logo = Image.open(args.logo).convert("RGBA")
    except Exception as e:
        print(f"The logo could not be opened ({e}). Use a PNG file.")
        return 1

    changed = 0
    for target in targets(package):
        saved = backup / target.relative_to(package)
        if not saved.exists():
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target, saved)
        target.write_bytes(render(logo, saved if target.suffix not in (".ico", ".svg") else target))
        changed += 1
    print(f"Logo applied to {changed} files. It shows after Open WebUI restarts (the setup script does that).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
