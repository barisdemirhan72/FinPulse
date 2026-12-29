"""Finansal Piyasa Pipeline - web arayüzü (Flask).

Çalıştırma (proje klasöründe, .venv aktifken, veritabanı açıkken):
    python app/server.py                   # http://127.0.0.1:8000

Sohbet için .env içinde GROQ_API_KEY tanımlı olmalı (yoksa sohbet sekmesi kapalı kalır, geri kalan çalışır).
Güvenlik: yalnızca 127.0.0.1'e bağlanır (aynı bilgisayardan erişilir); veritabanına SALT OKUNUR kullanıcıyla bağlanması önerilir
(scripts/create_readonly_user.py).
"""
from __future__ import annotations

import hmac
import os
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))      # db, chat_tools, chatbot, services

from flask import Flask, Response, jsonify, render_template, request   # noqa: E402

import chatbot       # noqa: E402
import db            # noqa: E402
import live as live_mod  # noqa: E402
import quotes        # noqa: E402
import services      # noqa: E402

MAX_MESSAGE_CHARS = 1000
MAX_HISTORY_TURNS = 10
RATE_LIMIT_PER_MIN = 20


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["CHAT_CLIENT_FACTORY"] = _default_client            # testlerde sahte istemciyle değiştirilir
    hits: dict[str, deque] = defaultdict(deque)

    @app.get("/healthz")
    def healthz():                       # Docker sağlık kontrolü: kimlik doğrulaması ve veritabanı gerektirmez
        return "ok", 200, {"Content-Type": "text/plain"}

    @app.before_request
    def basic_auth():
        """APP_AUTH_USER ve APP_AUTH_PASSWORD tanımlıysa tüm sayfalar kullanıcı adı/şifre ister (ağda paylaşım için)."""
        user, pwd = os.getenv("APP_AUTH_USER"), os.getenv("APP_AUTH_PASSWORD")
        if not (user and pwd) or request.path == "/healthz":
            return None
        a = request.authorization
        if a and hmac.compare_digest((a.username or "").encode(), user.encode()) \
                and hmac.compare_digest((a.password or "").encode(), pwd.encode()):
            return None
        return Response("Giris gerekli", 401, {"WWW-Authenticate": 'Basic realm="Borsa Pipeline"'})

    @app.after_request
    def security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; "
                                                   "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'")
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        return render_template("index.html", readonly=db.using_readonly())

    @app.get("/api/health")
    def health():
        try:
            db.query("SELECT 1")
            return jsonify(ok=True, readonly=db.using_readonly())
        except Exception:  # noqa: BLE001
            return jsonify(ok=False, hata="Veritabanina baglanilamadi. Docker/veritabani acik mi?"), 503

    def guarded(fn):
        def wrapper(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as exc:  # noqa: BLE001
                app.logger.exception("istek hatasi")
                first = (str(getattr(exc, "orig", exc)).strip().splitlines() or [""])[0][:200]   # sifre icermez
                return jsonify(hata="Veri okunamadi. Veritabani acik mi ve gerekli SQL dosyalari uygulandi mi?",
                               ayrinti=f"{type(exc).__name__}: {first}"), 503
        wrapper.__name__ = fn.__name__
        return wrapper

    @app.get("/api/assets")
    @guarded
    def assets():
        return jsonify(services.assets())

    @app.get("/api/signals")
    @guarded
    def signals():
        return jsonify(services.signals())

    @app.get("/api/asset/<path:ticker>")
    @guarded
    def asset(ticker):
        out = services.asset_detail(ticker, request.args.get("aralik", "1yil"))
        return (jsonify(out), 200) if out else (jsonify(hata="Bilinmeyen varlik"), 404)

    @app.get("/api/scorecard")
    @guarded
    def scorecard():
        return jsonify(services.scorecard(request.args.get("hedef", "Yon")))

    @app.get("/api/confusion")
    @guarded
    def confusion():
        out = services.confusion(request.args.get("ticker", ""), request.args.get("model", ""),
                                 request.args.get("hedef", "Yon"))
        return (jsonify(out), 200) if out else (jsonify(hata="Sonuc bulunamadi"), 404)

    @app.post("/api/portfolio")
    def portfolio():
        if not request.is_json:
            return jsonify(hata="Content-Type application/json olmali."), 415
        now, q = time.time(), hits["p:" + (request.remote_addr or "?")]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= 60:
            return jsonify(hata="Cok fazla istek. Bir dakika sonra tekrar dene."), 429
        q.append(now)
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(services.portfolio(body.get("varliklar")))
        except ValueError as exc:                       # kullanıcı girdisi hatası: mesaj güvenle gösterilebilir
            return jsonify(hata=str(exc)), 400
        except Exception as exc:  # noqa: BLE001
            app.logger.exception("portfoy hatasi")
            return jsonify(hata="Simulasyon hesaplanamadi. Veritabani acik mi?",
                           ayrinti=f"{type(exc).__name__}"), 503

    @app.get("/api/panel")
    @guarded
    def panel():
        return jsonify(services.panel())

    @app.get("/api/panel/asset/<path:ticker>")
    @guarded
    def panel_asset(ticker):
        r = services.asset_last_days(ticker[:20])
        return (jsonify(r), 200) if r else (jsonify(hata="Varlik bulunamadi."), 404)

    @app.get("/api/panel/confusion")
    @guarded
    def panel_confusion():
        r = services.confusion_v2(request.args.get("ticker", "ALL")[:20], request.args.get("model", "")[:30], request.args.get("hedef", "up"))
        return (jsonify(r), 200) if r else (jsonify(hata="Bu secim icin sonuc yok."), 404)

    @app.get("/api/panel/live-test")
    @guarded
    def panel_live_test():
        a = request.args
        r = services.live_test(a.get("ticker", "ALL")[:20], a.get("model", "")[:30], a.get("hedef", "up"), a.get("since", "")[:10])
        return (jsonify(r), 200) if r else (jsonify(hata="Gecersiz secim."), 404)

    @app.get("/api/anomalies")
    @guarded
    def anomalies_route():
        return jsonify(services.anomalies())

    @app.get("/api/quotes")
    def quotes_route():
        """Gün içi (gecikmeli) fiyatlar; Yahoo'dan, 30 sn önbellekli. Veritabanına yazılmaz."""
        try:
            return jsonify(quotes.snapshot())
        except Exception as exc:  # noqa: BLE001
            return jsonify(hata="Anlik fiyatlar alinamadi.", ayrinti=(type(exc).__name__ + ": " + str(exc))[:200]), 503

    @app.get("/api/live-status")
    def live_status():
        """Airflow'un anlık durumu (REST API) + veritabanı kaydı. Airflow kapalıysa veritabanı kaydı döner."""
        try:
            return jsonify(live_mod.status())
        except Exception as exc:  # noqa: BLE001
            return jsonify(hata="Durum okunamadi.", ayrinti=type(exc).__name__), 503

    @app.get("/api/live")
    @guarded
    def live():
        return jsonify(services.live(request.args.get("tumu") != "1"))

    @app.get("/api/pipeline")
    @guarded
    def pipeline():
        return jsonify(services.pipeline())

    @app.get("/api/chat/status")
    def chat_status():
        return jsonify(aktif=bool(os.getenv("GROQ_API_KEY")) or app.config["CHAT_CLIENT_FACTORY"] is not _default_client,
                       model=chatbot.DEFAULT_MODEL)

    @app.post("/api/chat")
    def chat():
        if not request.is_json:
            return jsonify(hata="Content-Type application/json olmali."), 415
        body = request.get_json(silent=True) or {}
        msg, history = body.get("message"), body.get("history", [])
        if not isinstance(msg, str) or not msg.strip() or len(msg) > MAX_MESSAGE_CHARS:
            return jsonify(hata=f"Mesaj 1-{MAX_MESSAGE_CHARS} karakter olmali."), 400
        if not isinstance(history, list) or len(history) > MAX_HISTORY_TURNS * 2:
            return jsonify(hata="Gecmis cok uzun."), 400
        clean = []
        for h in history:
            if (not isinstance(h, dict) or h.get("role") not in ("user", "assistant")
                    or not isinstance(h.get("content"), str) or len(h["content"]) > 4000):
                return jsonify(hata="Gecersiz gecmis."), 400
            clean.append({"role": h["role"], "content": h["content"]})
        now, q = time.time(), hits[request.remote_addr or "?"]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_LIMIT_PER_MIN:
            return jsonify(hata="Cok fazla istek. Bir dakika sonra tekrar dene."), 429
        q.append(now)
        try:
            client = app.config["CHAT_CLIENT_FACTORY"]()
        except RuntimeError as exc:
            return jsonify(hata=str(exc)), 503
        try:
            answer, used = chatbot.run_chat_turn(client, clean, msg.strip())
        except Exception as exc:  # noqa: BLE001
            return jsonify(hata=_friendly_error(exc)), 502
        return jsonify(cevap=answer, kullanilan_araclar=[u["ad"] for u in used])

    return app


def _default_client():
    if not os.getenv("GROQ_API_KEY"):
        raise RuntimeError("Sohbet kapali: .env dosyasina GROQ_API_KEY ekle ve sunucuyu yeniden baslat.")
    from groq import Groq
    return Groq(timeout=45.0, max_retries=1)


def _friendly_error(exc: Exception) -> str:
    """Ayrıntıyı (anahtar, istek içeriği) kullanıcıya sızdırmadan anlaşılır mesaj verir."""
    name = type(exc).__name__
    if name == "AuthenticationError":
        return "API anahtari gecersiz. .env icindeki GROQ_API_KEY degerini kontrol et."
    if name == "RateLimitError":
        return "Groq ucretsiz katman istek/token siniri doldu. Bir dakika bekleyip tekrar dene (veya GROQ_MODEL=llama-3.1-8b-instant dene)."
    if name in ("APIConnectionError", "APITimeoutError"):
        return "API'ye baglanilamadi. Internet baglantini kontrol et."
    if name == "PermissionDeniedError" or name == "BadRequestError":
        return "API istegi reddedildi (model adi gecersiz veya hesap kisitli olabilir). console.groq.com ayarlarini kontrol et."
    return "Sohbet su an cevap veremiyor."


if __name__ == "__main__":
    port = int(os.getenv("APP_PORT", "8000"))
    print(f"Arayuz: http://127.0.0.1:{port}  (durdurmak icin Ctrl+C)")
    create_app().run(host="127.0.0.1", port=port, debug=False)
