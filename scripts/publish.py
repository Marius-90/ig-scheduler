#!/usr/bin/env python3
"""Pubblica su Instagram il prossimo post in scadenza di posts.json.

Usa solo la libreria standard. Pensato per girare ogni ~20 minuti da GitHub Actions:
a ogni esecuzione pubblica AL MASSIMO un post (il piu' vecchio tra quelli dovuti).

Variabili d'ambiente:
  IG_ACCESS_TOKEN   token Instagram (obbligatorio, tranne con --dry-run)
  IG_USER_ID        id dell'account Instagram (default: "me")
  IG_API_VERSION    versione API (default: v23.0)
  IG_GRAPH_BASE     solo per i test (default: https://graph.instagram.com)
  IMAGE_BASE_URL    URL pubblico della radice del repo (default: raw.githubusercontent.com
                    ricavato da GITHUB_REPOSITORY e GITHUB_REF_NAME)
  MAX_LATE_HOURS    oltre questo ritardo il post viene marcato "missed" (default: 12)
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
POSTS_FILE = ROOT / "posts.json"
MAX_ATTEMPTS = 3


def log(msg):
    print(msg, flush=True)


def load():
    return json.loads(POSTS_FILE.read_text(encoding="utf-8"))


def save(data):
    POSTS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def validate(post):
    imgs = post["images"]
    if not 1 <= len(imgs) <= 10:
        raise ValueError("un post deve avere da 1 a 10 immagini")
    if len(post["caption"]) > 2200:
        raise ValueError("caption oltre 2200 caratteri")
    if post["caption"].count("#") > 30:
        raise ValueError("piu' di 30 hashtag")
    for rel in imgs:
        p = ROOT / rel
        if not p.is_file():
            raise ValueError(f"immagine mancante: {rel}")
        if p.suffix.lower() not in (".jpg", ".jpeg"):
            raise ValueError(f"l'API accetta solo JPEG: {rel}")
        if p.stat().st_size > 8 * 1024 * 1024:
            raise ValueError(f"immagine oltre 8 MB: {rel}")


def image_url(rel):
    base = os.environ.get("IMAGE_BASE_URL")
    if not base:
        repo = os.environ.get("GITHUB_REPOSITORY")
        ref = os.environ.get("GITHUB_REF_NAME", "main")
        if not repo:
            raise RuntimeError("imposta IMAGE_BASE_URL o GITHUB_REPOSITORY")
        base = f"https://raw.githubusercontent.com/{repo}/{ref}"
    return f"{base.rstrip('/')}/{urllib.parse.quote(rel)}"


def check_url(url):
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "ig-scheduler"})
    with urllib.request.urlopen(req, timeout=30) as r:
        ctype = r.headers.get("Content-Type", "")
        if r.status != 200 or not ctype.startswith("image/"):
            raise RuntimeError(f"URL non valido ({r.status}, {ctype}): {url}")


class IG:
    def __init__(self, token, user_id, version):
        self.token = token
        self.base = f"{os.environ.get('IG_GRAPH_BASE') or 'https://graph.instagram.com'}/{version}"
        self.uid = user_id

    def _call(self, method, path, params):
        params = dict(params, access_token=self.token)
        url = f"{self.base}/{path}"
        data = None
        if method == "GET":
            url += "?" + urllib.parse.urlencode(params)
        else:
            data = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(url, data=data, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            raise RuntimeError(f"Instagram API {e.code} su {path}: {body}") from None

    def whoami(self):
        return self._call("GET", self.uid, {"fields": "id,username"})

    def container(self, **params):
        return self._call("POST", f"{self.uid}/media", params)["id"]

    def wait_ready(self, cid, timeout=180):
        end = time.time() + timeout
        while time.time() < end:
            st = self._call("GET", cid, {"fields": "status_code"}).get("status_code")
            if st == "FINISHED":
                return
            if st in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"container {cid} in stato {st}")
            time.sleep(4)
        raise RuntimeError(f"container {cid} non pronto entro {timeout}s")

    def publish(self, cid):
        return self._call("POST", f"{self.uid}/media_publish", {"creation_id": cid})["id"]

    def permalink(self, media_id):
        try:
            return self._call("GET", media_id, {"fields": "permalink"}).get("permalink")
        except RuntimeError:
            return None


def publish_post(ig, post, urls):
    if len(urls) == 1:
        cid = ig.container(image_url=urls[0], caption=post["caption"])
    else:
        children = []
        for u in urls:
            child = ig.container(image_url=u, is_carousel_item="true")
            ig.wait_ready(child)
            children.append(child)
        cid = ig.container(media_type="CAROUSEL", children=",".join(children), caption=post["caption"])
    ig.wait_ready(cid)
    return ig.publish(cid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="non chiama Instagram, mostra cosa farebbe")
    ap.add_argument("--now", help="orologio simulato, ISO locale es. 2026-12-21T18:35 (per i test)")
    ap.add_argument("--skip-url-check", action="store_true")
    ap.add_argument("--check-token", action="store_true",
                    help="verifica token e ID account (nessuna pubblicazione) ed esce")
    ap.add_argument("--force-first", action="store_true",
                    help="solo con --dry-run: considera dovuto il primo post pending (prova end-to-end)")
    args = ap.parse_args()

    if args.check_token:
        try:
            ig = IG(os.environ["IG_ACCESS_TOKEN"], os.environ.get("IG_USER_ID") or "me",
                    os.environ.get("IG_API_VERSION") or "v23.0")
            info = ig.whoami()
            log(f"Token valido. Account: @{info.get('username')} (id {info.get('id')})")
            return 0
        except Exception as e:  # noqa: BLE001
            log(f"Verifica token FALLITA: {e}")
            return 1

    data = load()
    tz = ZoneInfo(data.get("timezone", "Europe/Rome"))
    now = datetime.fromisoformat(args.now).replace(tzinfo=tz) if args.now else datetime.now(tz)
    max_late = float(os.environ.get("MAX_LATE_HOURS", "12"))

    failed = False
    due = []
    for post in data["posts"]:
        if post["status"] != "pending":
            continue
        when = datetime.fromisoformat(post["when"]).replace(tzinfo=tz)
        if args.force_first and args.dry_run:
            due.append((when, post))
            break
        if when > now:
            continue
        late_h = (now - when).total_seconds() / 3600
        if late_h > max_late:
            post["status"] = "missed"
            log(f"[{post['id']}] SALTATO: in ritardo di {late_h:.1f} h (limite {max_late:g} h)")
            failed = True
            continue
        due.append((when, post))

    if not due:
        log(f"Nessun post da pubblicare adesso ({now:%Y-%m-%d %H:%M %Z}).")
        if not args.dry_run:
            save(data)
        return 1 if failed else 0

    due.sort(key=lambda x: x[0])
    when, post = due[0]
    log(f"[{post['id']}] da pubblicare (previsto {when:%d/%m %H:%M}, {len(post['images'])} immagine/i)")

    if not args.dry_run:
        post["attempts"] = post.get("attempts", 0) + 1   # conta anche i tentativi falliti prima della chiamata
    try:
        validate(post)
        if args.dry_run and not (os.environ.get("IMAGE_BASE_URL") or os.environ.get("GITHUB_REPOSITORY")):
            urls = [f"<URL pubblico di {r}>" for r in post["images"]]
        else:
            urls = [image_url(r) for r in post["images"]]
        if args.dry_run:
            log("DRY-RUN, niente viene inviato. Caption:\n" + post["caption"])
            for u in urls:
                log(f"  immagine: {u}")
            if os.environ.get("GITHUB_REPOSITORY") and not args.skip_url_check:
                for u in urls:
                    check_url(u)
                log("Tutti gli URL delle immagini sono raggiungibili e restituiscono un'immagine.")
            return 0
        if not args.skip_url_check:
            for u in urls:
                check_url(u)
        token = os.environ["IG_ACCESS_TOKEN"]
        ig = IG(token, os.environ.get("IG_USER_ID") or "me", os.environ.get("IG_API_VERSION") or "v23.0")
        media_id = publish_post(ig, post, urls)
        post["status"] = "published"
        post["published_at"] = datetime.now(tz).isoformat(timespec="seconds")
        post["media_id"] = media_id
        link = ig.permalink(media_id)
        if link:
            post["permalink"] = link
        log(f"[{post['id']}] PUBBLICATO: {link or media_id}")
    except Exception as e:  # noqa: BLE001
        failed = True
        log(f"[{post['id']}] ERRORE: {e}")
        if not args.dry_run:
            post["last_error"] = str(e)[:500]
            if post.get("attempts", 0) >= MAX_ATTEMPTS:
                post["status"] = "error"
                log(f"[{post['id']}] {MAX_ATTEMPTS} tentativi falliti: stato 'error', serve un intervento")
    finally:
        if not args.dry_run:
            save(data)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
