<p align="center"><img src="app/static/logo.png" width="96" alt="FinPulse logosu"></p>

# FinPulse – Akıllı Yatırım ve Analiz Aracı

16 finansal varlığın (BIST hisseleri ve endeksleri, S&P 500, döviz, altın, gümüş, Brent petrol, Bitcoin) verisini her gün toplayan, temizleyen, tahmin üreten ve sonuçları web arayüzünde sunan uçtan uca bir veri hattı.

🌐 **Canlı demo:** [finpulse-u6rr.onrender.com](https://finpulse-u6rr.onrender.com/)
Site şifre korumalıdır; giriş bilgileri için proje sahibiyle iletişime geçin. Ücretsiz sunucu kullanıldığı için uzun süre girilmediyse ilk açılış yaklaşık 1 dakika sürebilir.

![Python](https://img.shields.io/badge/Python-3.12-blue?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.x-black?logo=flask&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Airflow](https://img.shields.io/badge/Apache%20Airflow-2.10-017CEE?logo=apacheairflow&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

> ⚠️ FinPulse bir ders projesidir, **yatırım tavsiyesi değildir**.

---

## 📌 İçindekiler

- [Proje Hakkında](#-proje-hakkında)
- [Özellikler](#-özellikler)
- [Ekran Görüntüleri](#-ekran-görüntüleri)
- [Veri Akışı: Yerel Sistem](#-veri-akışı-yerel-sistem)
- [Veri Akışı: Bulut Dağıtımı](#-veri-akışı-bulut-dağıtımı)
- [Modeller ve Sonuçlar](#-modeller-ve-sonuçlar)
- [Kullanılan Araçlar](#-kullanılan-araçlar)
- [Yerelde Kurulum](#-yerelde-kurulum)
- [Ayarlar](#-ayarlar)
- [Güvenlik](#-güvenlik)
- [Lisans ve Yazar](#-lisans-ve-yazar)

---

## 📖 Proje Hakkında

İlk sürüm yalnızca bir sonraki günün yönünü tahmin ediyordu. Danışman geri bildirimi ve hedef kullanıcıların (yatırımcılar ve yatırıma başlamak isteyenler) önerileriyle proje genişletildi:

- Daha anlaşılır bir arayüz
- Gün içi (anlık) piyasa takibi
- Büyük hareket olasılığı, oynaklık ve anomali tespiti
- Tahminlerin gerçek sonuçlarla karşılaştırıldığı canlı test
- Sohbet odaklı yapay zeka asistanı

## ✨ Özellikler

- **Günlük veri hattı:** veri çekme → kalite kontrolü → teknik göstergeler → tahmin → anomali taraması
- **Canlı piyasa:** gün içi fiyatlar (Yahoo Finance, bazı piyasalarda yaklaşık 15 dakika gecikmeli)
- **Tahminler:** ertesi günün yönü ve sert hareket riski; ayrıca 5 günlük yön ve oynaklık
- **Canlı test:** tahmin önce kaydedilir, gerçek sonuç geldiğinde puanlanır
- **Analiz:** model karşılaştırması, karışıklık matrisi, anomaliler
- **Portföy Laboratuvarı:** sanal portföyün geçmişteki kötü / tipik / iyi senaryoları
- **Sohbet:** Türkçe ve İngilizce soru cevaplayan asistan (Groq)
- **CSV indirme** ve arayüz içi rehber

## 🖼 Ekran Görüntüleri

**Canlı piyasa**

![Canlı piyasa](docs/canli-piyasa.png)

**Gelecek tahminleri**

![Tahminler](docs/tahminler.png)

**Portföy Laboratuvarı**

![Portföy Laboratuvarı](docs/portfoy.png)

**Karışıklık matrisi (geçmiş veride sınama)**

![Karışıklık matrisi](docs/karisiklik-matrisi.png)

## 🖥 Veri Akışı: Yerel Sistem

Ana sistem yerelde çalışır: PostgreSQL ve Airflow Docker içinde, web arayüzü Flask ile.

```mermaid
flowchart TD
    Y[(Yahoo Finance)]

    subgraph AF["Apache Airflow · her gün 08:30"]
        I[ingest<br/>ham veriyi çek] --> Q[quality<br/>temizle ve kontrol et]
        Q --> F[features<br/>teknik göstergeler]
        F --> P[predict<br/>modelleri eğit ve tahmin et]
        Q --> A[anomalies<br/>olağandışı hareketler]
        I --> N[news<br/>haber başlıkları]
    end

    subgraph DB["PostgreSQL · Docker, port 5433"]
        R[(raw_prices)]
        D[(prices_daily)]
        FD[(features_daily)]
        LP[(live_predictions)]
        AN[(anomalies)]
        NH[(news_headlines)]
        MM[(model_metrics)]
    end

    W["Haftalık eğitim DAG'ı<br/>pazar 10:00"]
    APP[Flask web arayüzü]
    U((Kullanıcı))
    G[Groq API]

    Y --> I
    I --> R --> Q
    Q --> D --> F
    F --> FD --> P
    P --> LP
    A --> AN
    N --> NH
    FD --> W --> MM
    LP --> APP
    AN --> APP
    NH --> APP
    MM --> APP
    Y -. gün içi fiyatlar .-> APP
    APP <--> G
    APP <--> U
```

Tahmin 08:30'da, yani hedef gün başlamadan kaydedilir. Sonuç ertesi veri geldiğinde doldurulur ve sonradan değiştirilmez.

## ☁️ Veri Akışı: Bulut Dağıtımı

Herkesin kurulum yapmadan deneyebilmesi için bir demo sürümü buluttadır.

```mermaid
flowchart LR
    GH[GitHub deposu]
    Y[(Yahoo Finance)]

    subgraph GA["GitHub Actions · her gün 08:30"]
        J[ingest → quality → features<br/>→ predict → anomalies → news]
    end

    N[(Neon<br/>bulut PostgreSQL)]

    subgraph RD["Render · Docker"]
        APP[Flask + gunicorn]
    end

    U((Kullanıcı))
    G[Groq API]

    GH -->|zamanlanmış iş akışı| J
    GH -->|her push sonrası yeni sürüm| APP
    Y --> J
    J -->|yazar| N
    N -->|salt okunur kullanıcı| APP
    Y -. gün içi fiyatlar .-> APP
    APP <--> G
    APP <-->|şifreli giriş| U
```

| Görev | Yerel | Bulut |
|---|---|---|
| Veritabanı | PostgreSQL (Docker) | Neon |
| Zamanlayıcı | Apache Airflow | GitHub Actions |
| Web | Flask | Flask + gunicorn (Render) |
| Haftalık model karnesi | Airflow DAG'ı | Yok (yerelden taşınan kayıtlar gösterilir) |

İki sistemin veritabanları ayrıdır. **Projenin canlı test sonuçları yerel sistemden alınır.**

## 🧠 Modeller ve Sonuçlar

**Modeller:** Logistic Regression, LightGBM ve Keras Sequential (MLP). Hepsi basit kıyas yöntemleriyle karşılaştırılır. Sınama, geleceği görmeyen *walk-forward* yöntemiyle yapılır ve karar eşiği doğrulama verisinden seçilir.

| Hedef | Sonuç (geçmiş veride sınama) |
|---|---|
| Ertesi günün yönü | Yazı-turaya yakın; "hep çoğunluk" kuralını geçemiyor |
| Büyük hareket | Gerçek bir sinyal var (PR-AUC, temel oranın yaklaşık 1,8 katı) |
| Oynaklık seviyesi (5 gün) | Dengeli doğruluk yaklaşık %64,6, ROC-AUC 0,689 (basit kural: 0,655); kesin kararlarda basit kural neredeyse aynı |

Büyük hareketler seyrek olduğu için bu hedefte tek başına *accuracy* yanıltıcıdır.

Canlı test raporu:

```bash
python scripts/forward_report.py --since 2026-12-25
```

## 🛠 Kullanılan Araçlar

| Alan | Araçlar |
|------|---------|
| Dil | Python, SQL, JavaScript, HTML, CSS |
| Veri | yfinance, pandas, NumPy, SQLAlchemy |
| Makine öğrenmesi | scikit-learn, LightGBM, TensorFlow / Keras |
| Web | Flask, Gunicorn, Plotly.js |
| Altyapı | PostgreSQL, Docker, Apache Airflow |
| Bulut | GitHub Actions, Neon, Render |
| Yapay zeka asistanı | Groq API (`openai/gpt-oss-120b`) |

## 🚀 Yerelde Kurulum

Gerekenler: **Git**, **Docker Desktop**, **Python 3.12**.

```powershell
git clone https://github.com/barisdemirhan72/FinPulse.git
cd FinPulse

copy .env.example .env          # sonra .env içindeki şifreleri değiştirin
docker compose up -d postgres airflow

py -m venv .venv
.venv\Scripts\Activate.ps1      # Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt -r requirements-app.txt

python -m src.ingest --backfill
python -m src.quality
python -m src.features
python -m src.train
python -m src.train_v2
python -m src.train_v2 --horizon 5
python -m src.train_v2 --vol
python -m src.predict
python -m src.anomalies --days 730
python -m src.news

python app/server.py
```

- Web arayüzü: **http://127.0.0.1:8010**
- Airflow: **http://localhost:8080**

## ⚙️ Ayarlar

Ayarlar `.env` dosyasından okunur (örnek: `.env.example`).

| Değişken | Açıklama |
|----------|----------|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Veritabanı bilgileri |
| `POSTGRES_HOST`, `POSTGRES_PORT` | Yerelde `localhost` ve `5433` |
| `APP_DB_USER`, `APP_DB_PASSWORD` | Arayüzün salt okunur kullanıcısı (`python scripts/create_readonly_user.py`) |
| `GROQ_API_KEY`, `GROQ_MODEL` | Sohbet asistanı (anahtar yoksa sohbet kapalıdır) |
| `APP_PORT` | Web arayüzünün portu |
| `AIRFLOW_URL` | Pipeline durumunun okunduğu adres (bulutta `none`) |
| `APP_AUTH_USER`, `APP_AUTH_PASSWORD` | Siteye giriş şifresi (dışarı açık kurulumda zorunlu tutun) |

## 🔒 Güvenlik

- `.env` Git'e yüklenmez; anahtar ve şifreler depoda bulunmaz.
- Bulut arayüzü veritabanına salt okunur kullanıcıyla bağlanır.
- GitHub Actions bağlantı bilgilerini *repository secrets* içinden alır.

## 📄 Lisans ve Yazar

[MIT Lisansı](LICENSE)

**Barış Demirhan** — İskenderun Teknik Üniversitesi, Bilgisayar Mühendisliği
Ders: Mühendislikte Bilgisayar Uygulamaları I
