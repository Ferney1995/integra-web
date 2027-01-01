#!/usr/bin/env python3
"""Publicador de INTEGRA para Facebook e Instagram (API oficial de Meta, gratis).

Lee redes/cola.json, publica lo que ya tocó y lo anota en redes/publicado.json.
La llave de la página llega solo como variable de entorno META_PAGE_TOKEN
(secreto de GitHub). Este script nunca la imprime.

Entrada de la cola (ejemplo):
{
  "id": "2027-01-05-tercerizacion",
  "cuando": "2027-01-05T10:00:00-05:00",
  "redes": ["facebook", "instagram"],
  "tipo": "imagen" | "reel" | "historia",
  "archivo": "redes/media/2027-01-05.jpg",   # imagen JPG o video MP4
  "portada": "redes/media/2027-01-05_portada.jpg",  # solo reel (opcional)
  "texto": "Texto del post con hashtags"
}
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

GRAPH = "https://graph.facebook.com"
SITIO = os.environ.get("SITIO_BASE", "https://integracomext.com").rstrip("/")
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLA = os.path.join(RAIZ, "redes", "cola.json")
HECHO = os.path.join(RAIZ, "redes", "publicado.json")
TOKEN = os.environ.get("META_PAGE_TOKEN", "").strip()
PAGINA_ID = os.environ.get("META_PAGE_ID", "563955706808967")
PRUEBA = "--prueba" in sys.argv  # no publica, solo muestra qué haría
VERIFICAR = "--verificar" in sys.argv  # solo revisa la llave y la conexión, no publica


class ErrorMeta(Exception):
    pass


def llamar(metodo, url, datos=None, cabeceras=None):
    datos = dict(datos or {})
    cab = dict(cabeceras or {})
    if url.startswith(GRAPH) and "Authorization" not in cab:
        datos["access_token"] = TOKEN
    cuerpo = None
    if metodo == "GET":
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(datos)
    else:
        cuerpo = urllib.parse.urlencode(datos).encode()
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        texto = e.read().decode(errors="replace")
        try:
            err = json.loads(texto).get("error", {})
            texto = f"{err.get('message')} (code {err.get('code')}, subcode {err.get('error_subcode')})"
        except Exception:
            texto = texto[:300]
        raise ErrorMeta(texto.replace(TOKEN, "***") if TOKEN else texto) from None


def g(ruta, **datos):
    return llamar("GET", f"{GRAPH}/{ruta}", datos)


def p(ruta, **datos):
    return llamar("POST", f"{GRAPH}/{ruta}", datos)


def conectar():
    """Devuelve (pagina, ig). Si la llave guardada es de usuario y no de página,
    saca la llave de la página en memoria (sin mostrarla) y avisa."""
    global TOKEN
    yo = g("me", fields="id,name")
    es_pagina = True
    try:
        pagina = g("me", fields="id,name,instagram_business_account{id,username}")
    except ErrorMeta as err:
        if "nonexisting field" not in str(err):
            raise
        es_pagina = False
    if not es_pagina:
        info = g("debug_token", input_token=TOKEN).get("data", {})
        vence = info.get("expires_at") or 0
        txt = "nunca" if vence == 0 else datetime.fromtimestamp(vence, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        print(f"AVISO: la llave guardada es de USUARIO ({yo.get('name')}), no de la página. Vence: {txt}.")
        cuentas = g("me/accounts", fields="id,name,access_token").get("data", [])
        elegida = next((c for c in cuentas if c["id"] == PAGINA_ID), cuentas[0] if len(cuentas) == 1 else None)
        if not elegida:
            raise ErrorMeta(f"No encontré la página {PAGINA_ID} entre las páginas de la llave")
        TOKEN = elegida["access_token"]
        print(f"::add-mask::{TOKEN}")
        pagina = g("me", fields="id,name,instagram_business_account{id,username}")
    return pagina, (pagina.get("instagram_business_account") or {})


def url_publica(ruta):
    return f"{SITIO}/{ruta.lstrip('/')}"


def esperar_url(url, intentos=20):
    """GitHub Pages tarda un poco en publicar archivos nuevos."""
    for _ in range(intentos):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        time.sleep(30)
    raise ErrorMeta(f"El archivo no está en línea todavía: {url}")


# ---------- Facebook ----------

def fb_imagen(pagina, e):
    r = p(f"{pagina}/photos", url=url_publica(e["archivo"]), message=e.get("texto", ""))
    return r.get("post_id") or r.get("id")


def fb_subir_video(upload_url, video_url):
    return llamar("POST", upload_url, {}, {"Authorization": f"OAuth {TOKEN}", "file_url": video_url})


def fb_reel(pagina, e):
    ini = p(f"{pagina}/video_reels", upload_phase="start")
    vid = ini["video_id"]
    up = ini.get("upload_url") or f"https://rupload.facebook.com/video-upload/v21.0/{vid}"
    fb_subir_video(up, url_publica(e["archivo"]))
    r = p(f"{pagina}/video_reels", upload_phase="finish", video_id=vid,
          video_state="PUBLISHED", description=e.get("texto", ""))
    if e.get("portada"):
        try:
            p(f"{vid}/thumbnails", source_url=url_publica(e["portada"]), is_preferred="true")
        except ErrorMeta as err:
            print(f"  aviso: portada de Facebook no aplicada: {err}")
    return r.get("post_id") or vid


def fb_historia(pagina, e):
    archivo = e["archivo"].lower()
    if archivo.endswith((".mp4", ".mov")):
        ini = p(f"{pagina}/video_stories", upload_phase="start")
        fb_subir_video(ini["upload_url"], url_publica(e["archivo"]))
        r = p(f"{pagina}/video_stories", upload_phase="finish", video_id=ini["video_id"])
    else:
        foto = p(f"{pagina}/photos", url=url_publica(e["archivo"]), published="false")
        r = p(f"{pagina}/photo_stories", photo_id=foto["id"])
    return r.get("post_id")


# ---------- Instagram ----------

def ig_esperar(contenedor):
    for _ in range(40):
        s = g(contenedor, fields="status_code,status")
        if s.get("status_code") == "FINISHED":
            return
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            raise ErrorMeta(f"Instagram rechazó el archivo: {s.get('status')}")
        time.sleep(15)
    raise ErrorMeta("Instagram tardó demasiado procesando el archivo")


def ig_publicar(ig, datos):
    c = p(f"{ig}/media", **datos)["id"]
    ig_esperar(c)
    return p(f"{ig}/media_publish", creation_id=c)["id"]


def ig_imagen(ig, e):
    return ig_publicar(ig, {"image_url": url_publica(e["archivo"]), "caption": e.get("texto", "")})


def ig_reel(ig, e):
    d = {"media_type": "REELS", "video_url": url_publica(e["archivo"]),
         "caption": e.get("texto", ""), "share_to_feed": "true"}
    if e.get("portada"):
        d["cover_url"] = url_publica(e["portada"])
    return ig_publicar(ig, d)


def ig_historia(ig, e):
    d = {"media_type": "STORIES"}
    if e["archivo"].lower().endswith((".mp4", ".mov")):
        d["video_url"] = url_publica(e["archivo"])
    else:
        d["image_url"] = url_publica(e["archivo"])
    return ig_publicar(ig, d)


ACCIONES = {
    ("facebook", "imagen"): fb_imagen, ("facebook", "reel"): fb_reel, ("facebook", "historia"): fb_historia,
    ("instagram", "imagen"): ig_imagen, ("instagram", "reel"): ig_reel, ("instagram", "historia"): ig_historia,
}


def leer(ruta, defecto):
    if not os.path.exists(ruta):
        return defecto
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def verificar():
    if not TOKEN:
        print("Falta el secreto META_PAGE_TOKEN en GitHub.")
        return 1
    pagina, ig = conectar()
    print(f"Llave OK. Página: {pagina.get('name')} ({pagina.get('id')})")
    print(f"Instagram vinculado: {ig.get('username') or 'NINGUNO'} ({ig.get('id') or '-'})")
    cola = leer(COLA, [])
    hecho = leer(HECHO, {})
    for e in cola:
        for ruta in filter(None, [e.get("archivo"), e.get("portada")]):
            if all(f"{e['id']}|{r}" in hecho for r in e.get("redes", [])):
                continue
            try:
                req = urllib.request.Request(url_publica(ruta), method="HEAD")
                with urllib.request.urlopen(req, timeout=30) as r:
                    print(f"Archivo en línea ({r.status}, {r.headers.get('Content-Type')}): {ruta}")
            except Exception as err:
                print(f"FALTA EN LÍNEA: {ruta} ({err})")
    if ig.get("id"):
        lim = g(f"{ig['id']}/content_publishing_limit", fields="quota_usage,config")
        print(f"Cupo de Instagram usado en 24 h: {lim}")
    return 0 if ig.get("id") else 1


def main():
    if VERIFICAR:
        return verificar()
    cola = leer(COLA, [])
    hecho = leer(HECHO, {})
    ahora = datetime.now(timezone.utc)
    pendientes = []
    for e in cola:
        cuando = datetime.fromisoformat(e["cuando"])
        for red in e.get("redes", []):
            clave = f"{e['id']}|{red}"
            if clave not in hecho and cuando <= ahora:
                pendientes.append((e, red, clave))
    if not pendientes:
        print("Nada por publicar ahora.")
        return 0
    if not TOKEN:
        print("Falta el secreto META_PAGE_TOKEN en GitHub.")
        return 1

    pagina, igc = conectar()
    pid = pagina["id"]
    ig = igc.get("id")
    print(f"Página: {pagina.get('name')} | Instagram: {igc.get('username')}")

    fallos = 0
    for e, red, clave in pendientes:
        print(f"- {e['id']} -> {red} ({e['tipo']})")
        if PRUEBA:
            continue
        try:
            for ruta in filter(None, [e.get("archivo"), e.get("portada")]):
                esperar_url(url_publica(ruta))
            destino = ig if red == "instagram" else pid
            if not destino:
                raise ErrorMeta("La página no tiene una cuenta de Instagram profesional vinculada")
            post = ACCIONES[(red, e["tipo"])](destino, e)
            hecho[clave] = {"post_id": post, "publicado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            print(f"  OK {post}")
        except ErrorMeta as err:
            fallos += 1
            hecho.setdefault("_errores", []).append({"clave": clave, "error": str(err),
                                                     "hora": datetime.now(timezone.utc).isoformat(timespec="seconds")})
            hecho[clave] = {"error": str(err)}
            print(f"  ERROR {err}")
    with open(HECHO, "w", encoding="utf-8") as f:
        json.dump(hecho, f, ensure_ascii=False, indent=2)
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
