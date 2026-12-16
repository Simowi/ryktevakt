"""Tester med oppdiktede svar. Ingen nettilgang, og ingenting skrives til data-mappen."""
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import collect as c

T0 = dt.datetime(2026, 12, 16, 12, tzinfo=c.UTC)


def rss(*saker):
    return ("<rss><channel>" + "".join(
        f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate><description>{b}</description>"
        + (f'<source url="{su}">{s}</source>' if s else "") + "</item>" for t, u, d, b, s, su in saker)
        + "</channel></rss>").encode()


D = "Tue, 15 Dec 2026 16:00:00 GMT"


class Verden:
    """Liksom-internett."""
    def __init__(self):
        self.tittel = {"v1": "Arsenal's January plans", "v2": "Arsenal transfer latest", "v3": "Nusa to Arsenal? #shorts"}
        self.kvote_etter = None
        self.sok = 0

    def hent(self, url, params=None):
        p = params or {}
        if "news.google.com" in url:
            if "when:7d" not in p["q"] or p["gl"] != "GB":
                return rss()
            return rss(
                ("David Ornstein gives Nusa update - Fanside", "https://g/1", D, "", "Fanside", "https://www.fanside.example"),
                ("Ornstein: Nusa top of wish list - Sky Sports", "https://g/2", D, "", "Sky Sports", "https://www.skysports.com"),
                ("Nusa &amp; Arsenal: What we know - BBC", "https://g/3", D, "", "BBC", "https://www.bbc.com"),
                ("Five wingers for January - Blog", "https://g/4", D, "", "Blog", "https://blog.example"))
        if "nytimes.com" in url:
            return rss(("Nusa is the priority", "https://nytimes.com/a", D, "By David Ornstein. Arsenal", "", ""))
        if "theguardian" in url:
            return b"<ikke xml"
        if "gdelt" in url:
            return b'{"articles":[]}'
        if "bsky" in url:
            return b'{"feed":[]}'
        if "googleapis" in url:
            return json.dumps(self.yt(url.rsplit("/", 1)[-1], p)).encode()
        return rss()

    def yt(self, metode, p):
        if metode == "search":
            self.sok += 1
            if self.kvote_etter is not None and self.sok > self.kvote_etter:
                raise c.Kildefeil("www.googleapis.com svarte 403 quotaExceeded")
            return {"items": [{"id": {"videoId": "v3"}}] if p["order"] == "date" else []}
        if metode == "channels":
            return {"items": [{"id": "UC" + p["forHandle"][1:], "snippet": {"title": p["forHandle"]}}]}
        if metode == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": v}} for v in ("v1", "v2")] if p["playlistId"] == "UUath" else []}
        ut = []
        for i in p["id"].split(","):
            if i in self.tittel or i == "i6C8BXM73fg":
                ut.append({"id": i, "snippet": {
                    "title": self.tittel.get(i, "x"), "channelId": "UCfan" if i == "v3" else "UCath",
                    "channelTitle": "Fan" if i == "v3" else "The Athletic FC", "publishedAt": "2026-12-15T12:00:00Z",
                    "description": "David Ornstein on Nusa and Arsenal" if i == "v1" else "Arsenal"},
                    "contentDetails": {"duration": "PT45S" if i == "v3" else "PT30M1S"}, "statistics": {"viewCount": "12"}})
        return {"items": ut}


class Test(unittest.TestCase):
    def setUp(self):
        self.mappe = tempfile.TemporaryDirectory()
        self.v = Verden()
        for m in (mock.patch.object(c, "DATA", pathlib.Path(self.mappe.name)), mock.patch.object(c, "PAUSE", 0),
                  mock.patch.object(c, "hent", self.v.hent), mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": "hemmelig"}),
                  mock.patch("builtins.print")):
            m.start()
            self.addCleanup(m.stop)
        self.addCleanup(self.mappe.cleanup)

    def kjor(self, timer=0):
        with mock.patch.object(c, "naa", lambda: T0 + dt.timedelta(hours=timer)):
            c.main()
        d = json.loads((c.DATA / "antonio-nusa.json").read_text("utf-8"))
        return d, {p["tittel"]: p for p in d["poster"]}

    def test_kildeniva(self):
        _, p = self.kjor()
        self.assertEqual(p["David Ornstein gives Nusa update"]["niva"], "gjengitt")
        self.assertEqual(p["Ornstein: Nusa top of wish list"]["niva"], "direkte")
        self.assertEqual(p["Nusa & Arsenal: What we know"]["niva"], "etablert")
        self.assertEqual(p["Nusa is the priority"]["niva"], "direkte")
        self.assertFalse(p["Five wingers for January"]["i_tittel"])
        self.assertEqual(p["Arsenal's January plans"]["niva"], "direkte")
        self.assertEqual(p["Nusa to Arsenal? #shorts"]["type"], "short")
        self.assertNotIn("Arsenal transfer latest", p)

    def test_omdopt_video_fanges_og_ingen_dubletter(self):
        a, _ = self.kjor()
        b, _ = self.kjor(3)
        self.assertEqual(len(a["poster"]), len(b["poster"]))
        self.v.tittel["v2"] = "Nusa to Arsenal: Here we go?"
        _, p = self.kjor(6)
        e = p["Nusa to Arsenal: Here we go?"]["endringer"]
        self.assertEqual((e[0]["fra"], e[0]["til"]), ("Arsenal transfer latest", "Nusa to Arsenal: Here we go?"))
        self.v.tittel["v2"] = "Transfer latest"
        _, p = self.kjor(9)
        self.assertEqual(len(p["Transfer latest"]["endringer"]), 2)

    def test_slettet_video_fjernes(self):
        self.kjor()
        del self.v.tittel["v3"]
        _, p = self.kjor(3)
        self.assertNotIn("Nusa to Arsenal? #shorts", p)

    def test_kvote_brukt_opp_fortsetter_senere(self):
        self.v.kvote_etter = 5
        d, p = self.kjor()
        self.assertIn("Nusa to Arsenal? #shorts", p)
        f = json.loads((c.DATA / "tilstand.json").read_text())["historikk"]["antonio-nusa"]["youtube"]
        self.assertEqual(len(f), 4)
        self.v.kvote_etter = None
        self.kjor(24)
        f = json.loads((c.DATA / "tilstand.json").read_text())["historikk"]["antonio-nusa"]["youtube"]
        self.assertEqual(len(f), 24)

    def test_odelagt_kilde_stopper_ikke_resten(self):
        d, _ = self.kjor()
        s = {x["kilde"]: x for x in d["status"]}
        self.assertFalse(s["RSS: The Guardian"]["ok"])
        self.assertTrue(s["YouTube"]["ok"])

    def test_nokkelen_lekker_ikke(self):
        self.kjor()
        for f in c.DATA.iterdir():
            self.assertNotIn("hemmelig", f.read_text("utf-8"))

    def test_navnetreff(self):
        sp = json.loads((c.ROT / "config.json").read_text("utf-8"))["spillere"][0]
        self.assertFalse(c.nevner(sp, "Holiday in Nusa Penida"))
        self.assertFalse(c.nevner(sp, "Nusantara"))
        self.assertTrue(c.nevner(sp, "Antonio Nusa's agent"))


class TestNokkelIFeil(unittest.TestCase):
    def test_feilmelding_uten_adresse(self):
        import urllib.error
        with mock.patch.object(c, "PAUSE", 0), mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("x")):
            with self.assertRaises(c.Kildefeil) as e:
                c.hent("https://www.googleapis.com/x", {"key": "hemmelig"})
        self.assertNotIn("hemmelig", str(e.exception))


if __name__ == "__main__":
    unittest.main()
