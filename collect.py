#!/usr/bin/env python3
"""Ryktevakt: Samler omtale av spillere koblet til Arsenal. Bruker bare Pythons standardbibliotek."""
import calendar
import datetime as dt
import email.utils
import functools
import hashlib
import html
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROT = pathlib.Path(__file__).resolve().parent
DATA = pathlib.Path(os.environ.get("RYKTEVAKT_DATA", ROT / "data"))
UTC = dt.timezone.utc
PAUSE = float(os.environ.get("RYKTEVAKT_PAUSE", "1.5"))
YT = "https://www.googleapis.com/youtube/v3/"
SHORT_MAKS = 180  # YouTube tillater Shorts på inntil tre minutter


class Kildefeil(Exception):
    pass


def naa():
    return dt.datetime.now(UTC).replace(microsecond=0)


def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def fra_iso(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def hent(url, params=None):
    """Henter en adresse. Feilmeldinger inneholder aldri adressen, siden den kan ha nøkkelen i seg."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    vert = urllib.parse.urlsplit(url).hostname
    for forsok in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Ryktevakt/1.0 (personlig prosjekt)"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and forsok < 2:
                time.sleep(PAUSE * 4 * (forsok + 1))
                continue
            grunn = ""
            if vert == "www.googleapis.com":
                try:
                    grunn = " " + json.loads(e.read())["error"]["errors"][0]["reason"]
                except Exception:
                    pass
            raise Kildefeil(f"{vert} svarte {e.code}{grunn}") from None
        except Exception as e:
            if forsok < 2:
                time.sleep(PAUSE * 2)
                continue
            raise Kildefeil(f"{vert}: {type(e).__name__}") from None


def hent_json(url, params=None):
    raa = hent(url, params)
    try:
        return json.loads(raa)
    except ValueError:
        raise Kildefeil(f"{urllib.parse.urlsplit(url).hostname} ga ugyldig svar") from None


def les(navn, standard):
    try:
        return json.loads((DATA / navn).read_text("utf-8"))
    except FileNotFoundError:
        return standard


def skriv(navn, innhold):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / (navn + ".tmp")
    tmp.write_text(json.dumps(innhold, ensure_ascii=False, indent=1) + "\n", "utf-8")
    tmp.replace(DATA / navn)


def ren(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def har_ord(tekst, ord_):
    return re.search(r"(?<!\w)" + re.escape(ord_.lower()) + r"(?!\w)", (tekst or "").lower()) is not None


def nevner(spiller, tekst):
    t = (tekst or "").lower()
    for u in spiller.get("utelat", []):
        t = t.replace(u, " ")
    return har_ord(t, spiller["sokenavn"])


def nevner_klubb(cfg, tekst):
    return any(har_ord(tekst, o) for o in cfg["klubb"]["ord"])


def domene(url):
    d = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return d[4:] if d.startswith("www.") else d


def i_domener(d, liste):
    return any(d == x or d.endswith("." + x) for x in liste)


def vurder(cfg, post, tekst="", kanal=None):
    """Gir posten et kildenivå: direkte, gjengitt, etablert eller andre."""
    alt = f"{post['tittel']} {tekst}"
    for p in cfg["betrodde"]:
        navngitt = any(har_ord(alt, o) for o in p["sokeord"])
        egen = bool(kanal) and kanal == p.get("egen_kanal")
        hjemme = i_domener(post["domene"], p.get("hjem_domener", [])) or (kanal in p.get("hjem_kanaler", []))
        if egen or (navngitt and hjemme):
            return "direkte", p["navn"]
    for p in cfg["betrodde"]:
        if any(har_ord(post["tittel"], o) for o in p["sokeord"]):
            return "gjengitt", p["navn"]
    if i_domener(post["domene"], cfg["etablerte_domener"]) or kanal in cfg["etablerte_kanaler"]:
        return "etablert", None
    return "andre", None


@functools.lru_cache(maxsize=None)
def normal(s):
    return re.sub(r"\W+", "", (s or "").lower())


def nokkel(*deler):
    return hashlib.sha1("|".join(deler).encode()).hexdigest()[:14]


# ---------- Nyheter ----------

def rss_poster(raa, vert):
    try:
        rot = ET.fromstring(raa)
    except ET.ParseError:
        raise Kildefeil(f"{vert} ga ugyldig RSS") from None
    ut = []
    for it in rot.iter("item"):
        felt = {}
        for b in it:
            felt.setdefault(b.tag.split("}")[-1], b)
        def t(n):
            return (felt[n].text or "") if n in felt else ""
        try:
            tid = email.utils.parsedate_to_datetime(t("pubDate"))
            tid = tid if tid.tzinfo else tid.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            continue
        ut.append({
            "tittel": ren(t("title")), "url": t("link").strip(), "tid": tid,
            "tekst": ren(t("description")) + " " + ren(t("creator")),
            "kilde": ren(t("source")),
            "kilde_url": felt["source"].get("url", "") if "source" in felt else "",
        })
    return ut


def nyhet(cfg, spiller, tittel, url, kilde, dom, tid, via, tekst=""):
    if not tittel or not url.startswith(("https://", "http://")):
        return None
    p = {
        "id": nokkel("n", dom or kilde, normal(tittel)), "type": "nyhet", "tittel": tittel, "url": url,
        "kilde": kilde or dom, "domene": dom, "publisert": iso(tid), "via": via,
        "i_tittel": nevner(spiller, tittel),
    }
    p["niva"], p["person"] = vurder(cfg, p, tekst)
    return p


def google_nyheter(cfg, spiller, utgave, fra=None, til=None):
    q = f'"{spiller["sokenavn"]}" {cfg["klubb"]["navn"]} '
    q += f"after:{fra} before:{til}" if fra else "when:7d"
    raa = hent("https://news.google.com/rss/search",
               {"q": q, "hl": utgave["hl"], "gl": utgave["gl"], "ceid": utgave["ceid"]})
    ut, treff = [], rss_poster(raa, "news.google.com")
    for r in treff:
        tittel = r["tittel"]
        if r["kilde"] and tittel.endswith(" - " + r["kilde"]):
            tittel = tittel[: -len(r["kilde"]) - 3]
        p = nyhet(cfg, spiller, tittel, r["url"], r["kilde"], domene(r["kilde_url"]), r["tid"], "Google Nyheter")
        if p:
            ut.append(p)
    return ut, len(treff)


def google_periode(cfg, spiller, utgave, fra, til):
    """Deler perioden i to når Google når taket på rundt 100 treff."""
    ut, antall = google_nyheter(cfg, spiller, utgave, fra, til)
    time.sleep(PAUSE)
    dager = (til - fra).days
    if antall >= 95 and dager > 1:
        midt = fra + dt.timedelta(days=dager // 2)
        return google_periode(cfg, spiller, utgave, fra, midt) + google_periode(cfg, spiller, utgave, midt, til)
    return ut


def direkte_rss(cfg, spiller, kilde, cache):
    if kilde["url"] not in cache:
        cache[kilde["url"]] = rss_poster(hent(kilde["url"]), domene(kilde["url"]))
    ut = []
    for r in cache[kilde["url"]]:
        alt = f"{r['tittel']} {r['tekst']}"
        if nevner(spiller, alt) and (nevner_klubb(cfg, alt) or "arsenal" in kilde["url"] or "arseblog" in kilde["url"]):
            p = nyhet(cfg, spiller, r["tittel"], r["url"], kilde["navn"], kilde["domene"], r["tid"], "RSS", r["tekst"])
            if p:
                ut.append(p)
    return ut


def gdelt(cfg, spiller, maneder):
    d = hent_json("https://api.gdeltproject.org/api/v2/doc/doc", {
        "query": f'"{spiller["navn"]}" {cfg["klubb"]["navn"]}', "mode": "artlist", "format": "json",
        "maxrecords": "250", "sort": "datedesc", "timespan": f"{maneder}m"})
    ut = []
    for a in d.get("articles", []):
        try:
            tid = dt.datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except (KeyError, ValueError):
            continue
        tittel = re.sub(r"\s+([,.:;!?%’'])", r"\1", ren(a.get("title")))
        p = nyhet(cfg, spiller, tittel, a.get("url", ""), a.get("domain", ""), domene(a.get("url")), tid, "GDELT")
        if p:
            ut.append(p)
    return ut


def bluesky(cfg, spiller, person):
    d = hent_json("https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed",
                  {"actor": person["bluesky"], "limit": "100", "filter": "posts_no_replies"})
    ut = []
    for f in d.get("feed", []):
        post = f.get("post", {})
        if post.get("author", {}).get("handle") != person["bluesky"]:
            continue
        kort = (post.get("embed") or {}).get("external") or {}
        tekst = ren(post.get("record", {}).get("text", ""))
        alt = f"{tekst} {kort.get('title', '')} {kort.get('description', '')}"
        if not nevner(spiller, alt):
            continue
        rkey = post["uri"].rsplit("/", 1)[-1]
        ut.append({
            "id": nokkel("b", post["uri"]), "type": "innlegg", "tittel": (tekst or kort.get("title", ""))[:280],
            "url": f"https://bsky.app/profile/{person['bluesky']}/post/{rkey}", "kilde": f"{person['navn']} (Bluesky)",
            "domene": "bsky.app", "publisert": iso(fra_iso(post["record"]["createdAt"])), "via": "Bluesky",
            "i_tittel": nevner(spiller, tekst), "niva": "direkte", "person": person["navn"],
        })
    return ut


# ---------- YouTube ----------

def yt(metode, **params):
    params["key"] = os.environ["YOUTUBE_API_KEY"].strip()
    return hent_json(YT + metode, params)


def sekunder(v):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", v or "")
    if not m:
        return 0
    d, t, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + t * 3600 + mi * 60 + s


def yt_sok(sporring, fra, til=None, rekkefolge="date"):
    p = {"part": "id", "type": "video", "maxResults": "50", "order": rekkefolge, "q": sporring, "publishedAfter": iso(fra)}
    if til:
        p["publishedBefore"] = iso(til)
    return [i["id"]["videoId"] for i in yt("search", **p).get("items", []) if i.get("id", {}).get("videoId")]


def yt_detaljer(ider):
    ut, ider = {}, list(dict.fromkeys(ider))
    for i in range(0, len(ider), 50):
        d = yt("videos", part="snippet,contentDetails,statistics", id=",".join(ider[i:i + 50]), maxResults="50")
        for v in d.get("items", []):
            ut[v["id"]] = v
    return ut


def yt_kanaler(cfg, tilstand):
    """Finner kanal-ID én gang per kanal og lagrer den."""
    kjent, feil = tilstand.setdefault("kanaler", {}), []
    for k in cfg["youtube_kanaler"]:
        if k["id"] in kjent:
            continue
        if "fra_video" in k:
            v = yt_detaljer([k["fra_video"]]).get(k["fra_video"])
            treff = [{"id": v["snippet"]["channelId"], "snippet": {"title": v["snippet"]["channelTitle"]}}] if v else []
        else:
            treff = yt("channels", part="snippet", forHandle=k["handle"]).get("items", [])
        if treff:
            kjent[k["id"]] = {"kanal_id": treff[0]["id"], "navn": treff[0]["snippet"]["title"]}
        else:
            feil.append(k["navn"])
    return kjent, feil


def yt_opplastinger(kanal_id):
    d = yt("playlistItems", part="contentDetails", playlistId="UU" + kanal_id[2:], maxResults="50")
    return [i["contentDetails"]["videoId"] for i in d.get("items", [])]


def videopost(cfg, spiller, v, kanaler):
    s = v["snippet"]
    tekst = s.get("description", "")
    alt = " ".join([s["title"], tekst, " ".join(s.get("tags", []))])
    if not nevner(spiller, f"{s['title']} {tekst}") or not nevner_klubb(cfg, alt):
        return None
    kanal = next((k for k, i in kanaler.items() if i["kanal_id"] == s["channelId"]), None)
    lengde = sekunder(v.get("contentDetails", {}).get("duration"))
    p = {
        "id": "yt-" + v["id"], "type": "short" if 0 < lengde <= SHORT_MAKS else "video",
        "tittel": ren(s["title"]), "url": "https://www.youtube.com/watch?v=" + v["id"], "kilde": s["channelTitle"],
        "domene": "youtube.com", "publisert": iso(fra_iso(s["publishedAt"])), "via": "YouTube",
        "i_tittel": nevner(spiller, s["title"]), "lengde": lengde,
        "visninger": int(v.get("statistics", {}).get("viewCount", 0)),
    }
    p["niva"], p["person"] = vurder(cfg, p, tekst, kanal)
    return p


def samle_youtube(cfg, baser, tilstand, t):
    """Søker, følger faste kanaler, oppdaterer kjente videoer og oppdager titler som er endret."""
    feil, sett = [], {}
    kanaler, mangler = yt_kanaler(cfg, tilstand)
    if mangler:
        feil.append("Fant ikke kanal: " + ", ".join(mangler))
    for k in cfg["youtube_kanaler"]:
        if k["id"] in kanaler:
            try:
                for vid in yt_opplastinger(kanaler[k["id"]]["kanal_id"]):
                    sett[vid] = True
            except Kildefeil as e:
                feil.append(f"{k['navn']}: {e}")
    nyferdig = []
    try:
        for sp in cfg["spillere"]:
            for q in sp["youtube_sok"]:
                for vid in yt_sok(q, t - dt.timedelta(days=7)):
                    sett[vid] = True
            ferdig = tilstand["historikk"].setdefault(sp["id"], {}).setdefault("youtube", [])
            for fra, til in perioder(tilstand, cfg):
                if str(fra) in ferdig:
                    continue
                a, b = (dt.datetime.combine(x, dt.time(), UTC) for x in (fra, til))
                for vid in yt_sok(sp["youtube_sok"][0], a, b, "relevance"):
                    sett[vid] = True
                nyferdig.append((ferdig, str(fra)))
    except Kildefeil as e:  # For eksempel brukt opp dagskvoten: Ta vare på det vi har, og fortsett neste gang
        feil.append(f"Søk stoppet: {e}")

    titler = les("kanalvideoer.json", {})
    kjente = [p["id"][3:] for b in baser.values() for p in b["poster"].values() if p["id"].startswith("yt-")]
    alle = list(dict.fromkeys(list(sett) + kjente + list(titler)))
    svar = yt_detaljer(alle)
    for ferdig, maned in nyferdig:  # Først nå er videoene faktisk hentet
        ferdig.append(maned)

    for vid, v in svar.items():
        tittel = ren(v["snippet"]["title"])
        gammel = titler.get(vid)
        endringer = gammel["endringer"] if gammel else []
        if gammel and gammel["tittel"] != tittel:
            endringer = endringer + [{"fra": gammel["tittel"], "til": tittel, "oppdaget": iso(t)}]
        titler[vid] = {"tittel": tittel, "publisert": iso(fra_iso(v["snippet"]["publishedAt"])), "endringer": endringer}
        for sp in cfg["spillere"]:
            poster = baser[sp["id"]]["poster"]
            p = videopost(cfg, sp, v, kanaler)
            if p:
                if endringer:
                    p["endringer"] = endringer
                legg_til(poster, [p], t)
            elif "yt-" + vid in poster:
                # Navnet er fjernet fra videoen: Behold posten, men vis endringen.
                q = poster["yt-" + vid]
                q.update(tittel=tittel, i_tittel=False, endringer=endringer)
    # Slettede og private videoer fjernes, slik at vi ikke lagrer data YouTube ikke lenger viser.
    for vid in set(alle) - set(svar):
        titler.pop(vid, None)
        for b in baser.values():
            b["poster"].pop("yt-" + vid, None)
    fulgt = {p["id"][3:] for b in baser.values() for p in b["poster"].values() if p["id"].startswith("yt-")}
    grense = iso(t - dt.timedelta(days=30))
    skriv("kanalvideoer.json", {k: x for k, x in sorted(titler.items()) if k in fulgt or x["publisert"] > grense})
    return feil


# ---------- Felles ----------

def perioder(tilstand, cfg):
    """Kalendermåneder bakover fra oppstart, nyeste først."""
    slutt = fra_iso(tilstand["startet"]).date() + dt.timedelta(days=1)
    ut, aar, mnd = [], slutt.year, slutt.month
    for _ in range(cfg["historikk_maneder"]):
        fra = dt.date(aar, mnd, 1)
        til = min(slutt, fra + dt.timedelta(days=calendar.monthrange(aar, mnd)[1]))
        if til > fra:
            ut.append((fra, til))
        aar, mnd = (aar - 1, 12) if mnd == 1 else (aar, mnd - 1)
    return ut


def legg_til(poster, nye, t):
    nye_antall = 0
    for p in nye:
        gammel = poster.get(p["id"])
        if gammel is None and p["type"] == "nyhet":
            # Samme sak fra samme medium kan komme via flere kilder, med litt ulik adresse.
            gammel = next((g for g in poster.values() if g["type"] == "nyhet" and normal(g["tittel"]) == normal(p["tittel"])
                           and (g["domene"] == p["domene"] or g["url"] == p["url"])), None)
        if gammel:
            p["id"], p["funnet"] = gammel["id"], gammel["funnet"]
            if p["type"] == "nyhet":
                rang = ["direkte", "gjengitt", "etablert", "andre"]
                if rang.index(gammel["niva"]) < rang.index(p["niva"]):
                    p["niva"], p["person"] = gammel["niva"], gammel["person"]
                p["publisert"] = min(p["publisert"], gammel["publisert"])
                if gammel["via"] == "RSS":
                    p["via"], p["url"], p["kilde"] = gammel["via"], gammel["url"], gammel["kilde"]
        else:
            p["funnet"] = iso(t)
            nye_antall += 1
        poster[p["id"]] = p
    return nye_antall


def main():
    cfg = json.loads((ROT / "config.json").read_text("utf-8"))
    t = naa()
    tilstand = les("tilstand.json", {"startet": iso(t), "historikk": {}})
    status = []
    baser = {}
    for sp in cfg["spillere"]:
        d = les(sp["id"] + ".json", {"poster": []})
        baser[sp["id"]] = {"poster": {p["id"]: p for p in d["poster"]}}

    def kjor(navn, jobb):
        try:
            melding = jobb()
            status.append({"kilde": navn, "ok": True, "melding": melding or ""})
        except Kildefeil as e:
            status.append({"kilde": navn, "ok": False, "melding": str(e)})
        except Exception as e:  # Én ødelagt kilde skal ikke stoppe resten
            status.append({"kilde": navn, "ok": False, "melding": "Intern feil: " + type(e).__name__})
        s = status[-1]
        print(("OK  " if s["ok"] else "FEIL"), navn, s["melding"], flush=True)

    rss_cache = {}
    for kilde in cfg["rss"]:
        def jobb(kilde=kilde):
            n = sum(legg_til(baser[sp["id"]]["poster"], direkte_rss(cfg, sp, kilde, rss_cache), t) for sp in cfg["spillere"])
            return f"{n} nye"
        kjor("RSS: " + kilde["navn"], jobb)

    for utg in cfg["google_nyheter"]:
        def jobb(utg=utg):
            n = 0
            for sp in cfg["spillere"]:
                poster = baser[sp["id"]]["poster"]
                n += legg_til(poster, google_nyheter(cfg, sp, utg)[0], t)
                time.sleep(PAUSE)
                ferdig = tilstand["historikk"].setdefault(sp["id"], {}).setdefault("google-" + utg["gl"], [])
                for fra, til in perioder(tilstand, cfg):
                    if str(fra) not in ferdig:
                        n += legg_til(poster, google_periode(cfg, sp, utg, fra, til), t)
                        ferdig.append(str(fra))
            return f"{n} nye"
        kjor("Google Nyheter: " + utg["navn"], jobb)

    for person in cfg["betrodde"]:
        if person.get("bluesky"):
            def jobb(person=person):
                n = sum(legg_til(baser[sp["id"]]["poster"], bluesky(cfg, sp, person), t) for sp in cfg["spillere"])
                return f"{n} nye"
            kjor("Bluesky: " + person["navn"], jobb)

    for sp in cfg["spillere"]:
        h = tilstand["historikk"].setdefault(sp["id"], {})
        if not h.get("gdelt"):
            def jobb(sp=sp, h=h):
                n = legg_til(baser[sp["id"]]["poster"], gdelt(cfg, sp, cfg["historikk_maneder"]), t)
                h["gdelt"] = True
                return f"{n} nye"
            kjor("GDELT-historikk: " + sp["navn"], jobb)

    if os.environ.get("YOUTUBE_API_KEY", "").strip():
        def jobb():
            for_ = sum(len(b["poster"]) for b in baser.values())
            feil = samle_youtube(cfg, baser, tilstand, t)
            n = sum(len(b["poster"]) for b in baser.values()) - for_
            return "; ".join([f"{max(n, 0)} nye"] + feil)
        kjor("YouTube", jobb)
    else:
        status.append({"kilde": "YouTube", "ok": False, "melding": "Nøkkel mangler"})
        print("FEIL YouTube Nøkkel mangler")

    for sp in cfg["spillere"]:
        poster = sorted(baser[sp["id"]]["poster"].values(), key=lambda p: (p["publisert"], p["id"]), reverse=True)
        skriv(sp["id"] + ".json", {"spiller": sp["navn"], "startet": tilstand["startet"], "oppdatert": iso(t),
                                   "status": status, "poster": poster})
    skriv("tilstand.json", tilstand)
    if not any(s["ok"] for s in status):
        sys.exit("Ingen kilder svarte")


if __name__ == "__main__":
    main()
