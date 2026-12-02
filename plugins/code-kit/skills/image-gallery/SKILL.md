---
name: image-gallery
description: Show the user images through a browser gallery served over HTTP on 0.0.0.0 — left/right switching, one-click copy of each image's file name. Use whenever you are about to show, hand over or point the user at images: screenshots you took, rendered charts, generated pictures, before/after comparisons, "给我看看截图", "发图看看", "show me the screenshot", "let me see the images" — instead of printing local file paths.
---

# image-gallery: show images in a browser

The user looks at images in a browser page, not by opening files: you hand them a **URL** and the image **names**, never a local path.

## 1. Serve the images

```bash
python3 ~/.claude/skills/image-gallery/scripts/gallery.py show <image-or-dir> [<image-or-dir> ...]
```

- Arguments are image files or directories (a directory contributes its images, sorted by name, non-recursive). Order on the page = order of the arguments.
- The script binds `0.0.0.0`, forks the server into the background and returns at once; no `run_in_background` needed.
- One gallery at a time: `show` replaces the previous gallery and keeps its port (default `8765`, next free one if taken). An open page picks up the new set within 3 s by itself, so a later batch only needs "刷新/已更新" plus the names.
- Stdout lists `url:` lines (one per LAN / Tailscale address, plus localhost) and the image names. Exit code 1 means no image was found: fix the paths and rerun.

To show several groups the user should compare, pass them all in one `show` call, in the order they should be viewed.

## 2. Tell the user

Your reply carries exactly these, and stays path-free (no absolute paths, no `~/...`, no scratchpad directories) — the page and the script's stdout are path-free already:

- the `url:` lines from stdout (LAN address first; include the Tailscale `100.x` one if present),
- the image names in page order, each with a one-line note on what it shows when that helps,
- the controls in one line: ← / → or click the left/right half to switch, swipe on phone, "复制名称" button or `C` copies the current name.

When the user later refers to an image by its copied name, map it back to the file yourself.

## Other commands

- `gallery.py status` — URLs and names of the running gallery.
- `gallery.py stop` — stop it (do this when the user is done, or asks).
- `gallery.py show --port N ...` — force a port.
