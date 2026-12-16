# Sezgi: İç tehdit tespit ve müdahale

CERT r4.2 üzerinde çalışan bir kullanıcı ve varlık davranış analitiği (UEBA) sistemi. Kural ve anomali sinyallerini
zamanla azalan **birikimli bir risk skorunda** birleştirir, riske göre kademeli müdahale uygular ve her alarmın gerekçesini
gösterir. Tasarım projesi (BSM 401, Sakarya Üniversitesi); teknik şartname: [docs/TASARIM.md](docs/TASARIM.md).

**Sistem tanıtım sunumu:** [sunum.pdf](sunum.pdf) (ekran görüntüleriyle)

## Hızlı başlangıç (demo)

Gerekenler: Docker Desktop, [uv](https://docs.astral.sh/uv/) (`pip install --user uv`). Ham veri gerekmez; demo verisi
depoda hazırdır ve ilk açılışta yüklenir.

```
make up                        # takma ad anahtarını üretir, servisleri derleyip başlatır
open http://localhost:8080     # SOC panosu   (API: http://localhost:8000/health)
```

Giriş: `analist`, `yonetici`, `yonetici2`, `denetci`; parola `soc-1234`. Kimlik sunucusu (Keycloak) ilk açılışta
30–60 saniyede hazır olur. Parolalar yalnızca yerel demo içindir; değiştirmek için `.env.example` dosyasını `.env`
olarak kopyalayın. Portlar yalnızca `127.0.0.1` üzerinde açılır.

Demo verisini baştan yüklemek için: `docker compose down -v && docker compose up -d`.

## Ekranlar

| Ekran | Ne gösterir |
|---|---|
| Genel bakış | Dondurulan hesaplar, açık vakalar, en riskli kişiler, sık tetiklenen kurallar, canlı olay akışı |
| Vakalar | Replay saatine kadar açılan vakalar, risk sırasıyla |
| Vaka ayrıntısı | Risk zaman çizelgesi, tetiklenen kurallar, olaylar, "Neden bu skor?", analist kararı, kimlik sistemi, itiraz |
| Kullanıcı profili | Rol ve ekip, risk geçmişi, eski vakalar, kullandığı bilgisayarlar, ekibiyle karşılaştırma |
| İzleme listesi | Ayrılma riski: kariyer sitesi artışı ve ardışık USB kullanımı (alarm ve eylem üretmez) |
| İtirazlar | Engellenen kullanıcıların itirazları |
| Denetim izi | Zincirli işlem kaydı ve bütünlük doğrulaması (denetçi ve SOC yöneticisi) |

Üstteki replay çubuğu geçmiş veriyi canlı akış gibi oynatır (1x, 10x, 50x, max) ya da seçilen tarihe atlar.

### Müdahale ve hesap dondurma demosu

| Risk | Sistem | İnsan |
|---|---|---|
| 48 ve üzeri | Vaka açar | Analist inceler |
| 60 ve üzeri | İkinci doğrulama (MFA) ister | Analist karar verir |
| 90 ve üzeri, ek koşullarla | Hesabı geçici dondurur | SOC yöneticisi onaylar veya geri açar |

Eylemler kurgusal şirketin Keycloak alanında (http://localhost:8081) gerçekten uygulanır:

1. Bir vaka açın; **Kimlik sistemi** panelinde kullanıcının portal hesabı görünür.
2. Gizli pencerede **Şirket Portalı** bağlantısından paneldeki kullanıcı adı ve parolayla giriş yapın.
3. **Hesabı dondur**: portalda yeniden giriş reddedilir. **Hesabı yeniden aç** ile geri alınır.

`UEBA_ADAPTER=mock` ile eylemler uygulanmaz, yalnızca kaydedilir. Sistem gerçek bir kuruma bağlı değildir.

## Mimari

```
data/r4.2 (ham CSV, salt okunur)              data/answers (yalnızca ueba.evaluation)
   │  ingest: DuckDB akışı + HMAC takma ad ──► aylık Parquet (ham kimlik yok)
   ▼
features (saatlik, son 24 saat) ──► baseline (kişinin 30/90 günü ve rol grubu)
   ▼
rules (8 kural) + anomaly (Isolation Forest) ──► risk (72 saat ve 14 gün yarı ömürlü sayaçlar)
   ▼                                              ▼
explain (SHAP)                                 policy (vaka, müdahale, onay, itiraz, acil durdurma)
                                                  ▼
                        PostgreSQL ◄──► FastAPI ◄──► React panosu          Keycloak
```

Canlı ve çevrimdışı yol aynı puanlama kodunu kullanır. Takma adlar `HMAC-SHA256(secrets/hmac_key, kimlik)` ile
üretilir; anahtar depoya girmez.

| Klasör | İçerik |
|---|---|
| `src/ueba/` | Tek Python paketi: veri hattı, model, risk, politika, API, `ueba` komutları |
| `frontend/` | React + TypeScript panosu |
| `config/` | Eşikler, kural puanları, alan adı kategorileri |
| `db/` | Veritabanı şeması ve demo verisi |
| `tests/` | Küçük sentetik veriyle çalışan testler (ham veri gerekmez) |
| `e2e/` | Çalışan demoda uçtan uca test |

## Geliştirme

```
make setup      # Python bağımlılıkları
make test       # birim testleri
make smoke      # çalışan API'yi denetler
make e2e        # çalışan demoda uçtan uca test (tarayıcı, API, Keycloak)
make down       # servisleri durdurur
```

`make e2e` demo üzerinde gerçekten işlem yapar (dondurma, itiraz, replay) ve kayıt bırakır. Acil durdurma ve otomatik
önlem kontrolleri yalnızca temiz demoda çalışır: `docker compose down -v && docker compose up -d`.

## Hattı ham veriden yeniden üretmek

`data/r4.2/` (CERT r4.2) ve cevap anahtarı `data/answers/` gerekir. Uzun işleri arka planda çalıştırın.

```
make secret
uv run ueba discover && uv run ueba sample          # veri keşfi
uv run ueba ingest                                  # Parquet ve takma adlandırma
uv run ueba features                                # öznitelik, baseline, kural kanıtı
uv run ueba tune-floors --write
for s in 42 43 44 45 46; do uv run ueba calibrate --seed $s; done    # model ve doğrulama kalibrasyonu
uv run ueba make-extras && uv run ueba tune-thresholds               # alarm eşikleri (yalnızca doğrulama)
uv run ueba freeze                                  # test öncesi SHA-256 dondurma
for s in 42 43 44 45 46; do uv run ueba score --version iforest-v1-seed$s; done
uv run ueba evaluate                                # test dönemi, tek sefer
uv run ueba policy-thresholds

export DATABASE_URL=postgresql://ueba:change-me@localhost:5432/ueba   # çalışan demo veritabanı
uv run ueba replay --period test
uv run ueba shadow-report && uv run ueba demo-load
uv run ueba demo-events && uv run ueba demo-profiles
uv run ueba watchlist && uv run ueba watchlist-eval
```

## Veri seti ve atıf

Deneyler ve depodaki demo verisi (`db/demo/`), CERT Insider Threat Test Dataset r4.2'den türetilmiştir
(Carnegie Mellon University, ExactData, LLC ile). Veri sentetiktir.

> Lindauer, Brian (2020). *Insider Threat Test Dataset*. Carnegie Mellon University. Dataset.
> https://doi.org/10.1184/R1/12841247.v1

Lisans: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Demo verisinde kimlikler takma adlandırılmış,
kayıtlar süzülmüş, gruplanmış ve sistemin ürettiği risk sonuçları eklenmiştir.

## Kurallar

- `data/` git'e ve Docker imajlarına girmez.
- Cevap anahtarı yalnızca `ueba.evaluation` içinde okunur (testle zorlanır).
- `psychometric.csv` ve olay içerik alanları kullanılmaz.
- Hiçbir değer kendi zamanından sonraki veriye bağlı olamaz (testli).
- Eşikler yalnızca doğrulama döneminde ayarlanır; test dönemi bir kez koşulur.
