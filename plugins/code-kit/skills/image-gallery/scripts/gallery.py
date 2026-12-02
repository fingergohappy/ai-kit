#!/usr/bin/env python3
"""Serve images in a browser gallery (left/right switching, copy file name).

Usage:
  gallery.py show [--port N] PATH [PATH ...]   start (replacing any previous gallery), print URLs
  gallery.py stop                              stop the running gallery
  gallery.py status                            print the running gallery's URLs

PATH may be an image file or a directory (its images, sorted by name, non-recursive).
The server binds 0.0.0.0 and forks into the background; images are served by index only, so no local path ever
reaches the page or the stdout of this script.
"""
import argparse
import hashlib
import ipaddress
import json
import mimetypes
import os
import signal
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif", ".ico", ".tif", ".tiff"}
DEFAULT_PORT = 8765
STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache") / "image-gallery"
STATE_FILE = STATE_DIR / "server.json"


# ---------- collecting images ----------

def collect(paths):
    files, missing = [], []
    for p in paths:
        path = Path(p).expanduser()
        if path.is_dir():
            files += sorted((f for f in path.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS),
                            key=lambda f: f.name.lower())
        elif path.is_file():
            files.append(path)
        else:
            missing.append(path.name or str(p))
    seen, out = set(), []
    for f in files:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out, missing


# ---------- network ----------

def lan_ips():
    """Non-loopback IPv4 addresses, skipping docker bridges and fake-ip TUN ranges."""
    ips = []
    try:
        data = json.loads(subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True,
                                         timeout=3).stdout)
        for iface in data:
            name = iface.get("ifname", "")
            if name == "lo" or name.startswith(("docker", "br-", "veth", "virbr")):
                continue
            for a in iface.get("addr_info", []):
                ips.append(a["local"])
    except Exception:
        try:
            ips = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=3).stdout.split()
        except Exception:
            ips = []
    fake = ipaddress.ip_network("198.18.0.0/15")
    out = []
    for ip in ips:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version == 4 and not addr.is_loopback and addr not in fake:
            out.append(ip)
    return out


def bind_socket(port):
    """Bind 0.0.0.0:`port`. Raises OSError if the port is taken."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
    except OSError:
        s.close()
        raise
    s.listen(64)
    return s


# ---------- previous instance ----------

def read_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return None


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return "gallery.py" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="ignore")
    except OSError:
        return True


def stop_previous():
    st = read_state()
    if not st or not alive(st.get("pid", -1)):
        STATE_FILE.unlink(missing_ok=True)
        return None
    os.kill(st["pid"], signal.SIGTERM)
    for _ in range(50):
        if not alive(st["pid"]):
            break
        time.sleep(0.05)
    STATE_FILE.unlink(missing_ok=True)
    return st.get("port")


# ---------- HTTP ----------

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Image Gallery</title>
<style>
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#111;color:#eee;font:14px/1.4 system-ui,sans-serif}
body{display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:12px;padding:8px 12px;background:#1b1b1b;border-bottom:1px solid #2a2a2a}
#name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600;cursor:pointer}
#count{color:#999;font-variant-numeric:tabular-nums}
button{background:#2d2d2d;color:#eee;border:1px solid #444;border-radius:6px;padding:6px 12px;cursor:pointer;font:inherit}
button:hover{background:#3a3a3a}
#copy.ok{background:#1f5f2f;border-color:#2f8f4f}
main{flex:1;position:relative;min-height:0;display:flex;align-items:center;justify-content:center}
#img{max-width:100%;max-height:100%;object-fit:contain;user-select:none;-webkit-user-drag:none}
.nav{position:absolute;top:0;bottom:0;width:30%;display:flex;align-items:center;cursor:pointer;opacity:0;transition:opacity .15s}
.nav:hover{opacity:1}
.nav span{font-size:48px;padding:0 18px;color:#fff;text-shadow:0 0 8px #000}
#prev{left:0;justify-content:flex-start}#next{right:0;justify-content:flex-end}
#thumbs{display:flex;gap:6px;overflow-x:auto;padding:8px;background:#1b1b1b;border-top:1px solid #2a2a2a}
#thumbs img{height:64px;width:auto;border:2px solid transparent;border-radius:4px;cursor:pointer;opacity:.6;flex:none}
#thumbs img.on{border-color:#4a9eff;opacity:1}
#empty{color:#888}
</style></head><body>
<header>
  <button id="bprev" title="上一张 (←)">‹</button>
  <span id="count"></span>
  <button id="bnext" title="下一张 (→)">›</button>
  <span id="name" title="点击复制名称"></span>
  <button id="copy" title="复制图片名 (C)">复制名称</button>
</header>
<main>
  <img id="img" alt="">
  <div class="nav" id="prev"><span>‹</span></div>
  <div class="nav" id="next"><span>›</span></div>
  <div id="empty" hidden>没有图片</div>
</main>
<div id="thumbs"></div>
<script>
let items=[],ver=null,i=0;
const $=id=>document.getElementById(id);
function show(n){
  if(!items.length){$('img').hidden=true;$('empty').hidden=false;$('name').textContent='';$('count').textContent='0 / 0';return}
  i=(n+items.length)%items.length;
  $('img').hidden=false;$('empty').hidden=true;
  $('img').src='/img/'+i+'?v='+ver;
  $('name').textContent=items[i].name;
  $('count').textContent=(i+1)+' / '+items.length;
  document.title=items[i].name;
  document.querySelectorAll('#thumbs img').forEach((t,k)=>t.classList.toggle('on',k===i));
  const t=$('thumbs').children[i]; if(t) t.scrollIntoView({block:'nearest',inline:'center'});
  history.replaceState(null,'','#'+(i+1));
}
function copyText(s){
  // navigator.clipboard only exists in secure contexts (https/localhost); LAN http needs the fallback.
  if(navigator.clipboard&&window.isSecureContext) return navigator.clipboard.writeText(s);
  return new Promise((ok,fail)=>{
    const ta=document.createElement('textarea');ta.value=s;ta.setAttribute('readonly','');
    ta.style.cssText='position:fixed;top:0;left:0;opacity:0';document.body.appendChild(ta);
    ta.select();ta.setSelectionRange(0,s.length);
    const r=document.execCommand('copy');ta.remove();r?ok():fail();
  });
}
function copyName(){
  if(!items.length) return;
  const b=$('copy');
  copyText(items[i].name).then(()=>{b.textContent='已复制 ✓';b.classList.add('ok')},
                               ()=>{b.textContent='复制失败'})
    .finally(()=>setTimeout(()=>{b.textContent='复制名称';b.classList.remove('ok')},1200));
}
async function load(){
  const r=await fetch('/api/list',{cache:'no-store'});const d=await r.json();
  if(d.version===ver) return;
  const first=ver===null; ver=d.version; items=d.items;
  $('thumbs').innerHTML='';
  items.forEach((it,k)=>{const t=document.createElement('img');t.loading='lazy';t.src='/img/'+k+'?v='+ver;
    t.title=it.name;t.onclick=()=>show(k);$('thumbs').appendChild(t)});
  const h=parseInt(location.hash.slice(1));
  show(first&&h>0?h-1:0);
}
$('bprev').onclick=$('prev').onclick=()=>show(i-1);
$('bnext').onclick=$('next').onclick=()=>show(i+1);
$('copy').onclick=$('name').onclick=copyName;
document.addEventListener('keydown',e=>{
  if(e.ctrlKey||e.metaKey||e.altKey) return;
  if(e.key==='ArrowLeft'||e.key==='a'||e.key==='h') show(i-1);
  else if(e.key==='ArrowRight'||e.key==='d'||e.key==='l'||e.key===' ') {e.preventDefault();show(i+1)}
  else if(e.key==='c'||e.key==='y') copyName();
  else if(e.key==='Home') show(0); else if(e.key==='End') show(items.length-1);
});
let sx=null;
$('img').parentElement.addEventListener('touchstart',e=>{sx=e.touches[0].clientX},{passive:true});
$('img').parentElement.addEventListener('touchend',e=>{if(sx===null)return;const dx=e.changedTouches[0].clientX-sx;
  if(Math.abs(dx)>40) show(dx<0?i+1:i-1); sx=null});
load(); setInterval(()=>load().catch(()=>{}),3000);
</script></body></html>"""


def make_handler(images):
    version = hashlib.sha1("\n".join(str(p) for p in images).encode()).hexdigest()[:10]
    listing = json.dumps({"version": version, "items": [{"name": p.name} for p in images]}).encode()
    page = PAGE.encode()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, page, "text/html; charset=utf-8")
            if path == "/api/list":
                return self._send(200, listing, "application/json")
            if path.startswith("/img/"):
                try:
                    f = images[int(path[5:])]
                    data = f.read_bytes()
                except (ValueError, IndexError, OSError):
                    return self._send(404, b"not found", "text/plain")
                ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                return self._send(200, data, ctype, {"Content-Security-Policy": "script-src 'none'"})
            self._send(404, b"not found", "text/plain")

        do_HEAD = do_GET

    return H


def make_server(sock, handler):
    srv = ThreadingHTTPServer(("", 0), handler, bind_and_activate=False)
    srv.socket.close()
    srv.socket = sock
    srv.server_address = sock.getsockname()[:2]
    srv.daemon_threads = True
    return srv


# ---------- commands ----------

def print_urls(port, names):
    ips = lan_ips()
    print(f"port: {port}")
    for ip in ips:
        print(f"url: http://{ip}:{port}/")
    print(f"url: http://localhost:{port}/")
    if names is not None:
        print(f"images ({len(names)}):")
        for n in names:
            print(f"  {n}")


def cmd_show(args):
    images, missing = collect(args.paths)
    if missing:
        print("not found: " + ", ".join(missing), file=sys.stderr)
    if not images:
        print("error: no images to show", file=sys.stderr)
        return 1
    prev_port = stop_previous()
    sock = None
    candidates = [args.port] if args.port else ([prev_port] if prev_port else []) + list(
        range(DEFAULT_PORT, DEFAULT_PORT + 50))
    for port in candidates:
        try:
            sock = bind_socket(port)
            break
        except OSError:
            continue
    if sock is None:
        print("error: could not bind a port", file=sys.stderr)
        return 1
    port = sock.getsockname()[1]

    pid = os.fork()
    if pid:  # parent
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({"pid": pid, "port": port, "names": [p.name for p in images]}))
        print_urls(port, [p.name for p in images])
        return 0
    # child: detach and serve
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
    make_server(sock, make_handler(images)).serve_forever()
    os._exit(0)


def cmd_stop(_):
    port = stop_previous()
    print(f"stopped gallery on port {port}" if port else "no gallery running")
    return 0


def cmd_status(_):
    st = read_state()
    if not st or not alive(st.get("pid", -1)):
        print("no gallery running")
        return 1
    print_urls(st["port"], st.get("names"))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", help="serve images (replaces any running gallery)")
    s.add_argument("--port", type=int, default=0, help=f"port (default: previous gallery's, else {DEFAULT_PORT}+)")
    s.add_argument("paths", nargs="+")
    sub.add_parser("stop", help="stop the running gallery")
    sub.add_parser("status", help="show the running gallery's URLs")
    args = ap.parse_args()
    return {"show": cmd_show, "stop": cmd_stop, "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
