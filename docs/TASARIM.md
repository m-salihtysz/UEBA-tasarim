# UEBA + SOAR İç Tehdit Platformu — Uygulama Şartnamesi

Bu dosya, v3 tasarım raporunun uygulamaya dönük ve düzeltilmiş halidir. Rapor ile bu dosya çelişirse **bu dosya geçerlidir**.
`KARAR GEREKİR` işareti gördüğünde tahmin etme; kullanıcıya sor.

## 0. Amaç

CERT r4.2 verisinde, geçerli kimlikle çalışan iç tehditleri kural + anomali sinyallerinin **birikimli** bir risk skoruyla tespit eden ve skora göre kademeli müdahale uygulayan bir platform. Varsayılan müdahale modu yalnızca gözlemdir (SHADOW).

Başarı ölçütü: günde 5 vaka alarm bütçesi altında **aktör düzeyi recall** (zaman bazlı test döneminde, tek seferlik koşu, bootstrap güven aralığıyla).

## 1. Veri

```
data/
  r4.2/            logon.csv device.csv file.csv email.csv http.csv LDAP/   (salt okunur)
  answers/         cevap anahtarı (yalnızca ueba.evaluation okuyabilir)
  unused/          psychometric.csv (KULLANILMAZ)
  parquet/         üretilir
  sample/          üretilir (küçük test dilimi)
  tmp/             DuckDB taşma dizini
```

- Ham veri yaklaşık 20 GB. `http.csv` en büyüğü. **Hiçbir dosya tamamen belleğe alınmaz**; DuckDB ile akış (streaming) okunur. `DuckDB memory_limit` ve `threads` ortam değişkeniyle ayarlanır (varsayılan 3GB / 4).
- **Şema varsayma, keşfet.** Faz 0'da her dosya için `DESCRIBE`, tarih biçimi, satır sayısı ve tarih aralığı çıkarılır. Aşağıdaki varsayımlar r4.2'de doğrulanmalıdır; değilse ilgili öznitelik/kural uyarlanır ve `reports/faz0_veri_kesfi.md` içinde belirtilir:
  1. `file.csv` içinde çıkarılabilir ortama kopyalama bayrağı var mı? Yoksa vekil: aynı kullanıcı ve PC'de USB bağlıyken (Connect–Disconnect aralığı) yapılan dosya erişimleri.
  2. `http.csv` içinde ziyaret/yükleme/indirme ayrımı var mı? Yoksa "yükleme" kuralı, bulut/paylaşım kategorisindeki daha önce görülmemiş alan adına erişim olarak çalışır.
  3. PC sahipliği LDAP'te yok. Vekil: kullanıcının eğitim dönemindeki en sık kullandığı PC. Birden çok kullanıcının kullandığı (paylaşılan) PC'ler tespit edilir ve "başkasına atanmış PC" ve "eşzamanlı çoklu cihaz" kurallarında dışlanır.
  4. LDAP aylık anlık görüntüdür. **KARAR (Faz 0 onayı):** t anındaki ay için bir önceki ayın görüntüsü kullanılır (Mart 2010 → 2010-02; Ocak 2010 → 2009-12). Ay içindeki görüntü kullanılmaz.
- **Cevap anahtarı** (`answers/`): şemayı Faz 0'da keşfet (muhtemelen bir insider listesi + senaryo ayrıntı dosyaları). Kullanıcı başına `attack_start` ve `attack_end` (ilk ve son kötü niyetli olay) çıkar.
- **Etiketler:** Kullanıcı-gün, o gün ≥ 1 kötü niyetli olay varsa pozitif. Aktör, cevap anahtarında geçiyorsa insider.
- **Kullanılmayanlar (ana sistem):** psychometric.csv, olay içerik (`content`) alanları, LDAP'ten "sonradan listeden çıkma" (İK/ayrılma) sinyali. Son ikisi yalnızca ablation bayrağıyla (varsayılan kapalı) denenir; İK sinyali "oracle, sızıntılı" diye etiketlenir.

## 2. Repo yapısı ve mimari

```
CLAUDE.md  README.md  compose.yaml  Makefile  pyproject.toml  .env.example
config/default.yaml        eşikler, yarı ömürler, λ, seed, dönem tarihleri, ablation bayrakları
config/domain_categories.csv
secrets/                   git-ignored (hmac_key)
src/ueba/
  common/ ingest/ features/ baseline/ rules/ anomaly/ risk/ explain/
  policy/ replay/ api/ evaluation/
frontend/                  React + Vite + TypeScript + ECharts
db/                        şema / migration
tests/                     pytest
reports/                   üretilen raporlar (commit edilir)
```

- Tek Python paketi (`ueba`), iki giriş noktası: CLI (`ueba <komut>`, pipeline) ve FastAPI uygulaması. Canlı ve çevrimdışı mod **aynı öznitelik/kural/risk kodunu** kullanır.
- `ueba.evaluation` dışındaki hiçbir modül `answers/` verisini okuyamaz (test ile zorlanır, bkz. 8).

Docker Compose servisleri (Apple Silicon / arm64 uyumlu imajlar):

| Servis | İçerik | Not |
| --- | --- | --- |
| db | PostgreSQL 16 | kalıcı volume |
| api | FastAPI + replay + politika | `/health` ucu |
| frontend | React build, nginx | |
| pipeline | `profiles: ["pipeline"]` | tek seferlik: `docker compose run --rm pipeline ueba ...` |
| evaluation | `profiles: ["evaluation"]` | `data/answers` yalnızca burada salt okunur bağlanır |

- `data/r4.2` pipeline'a salt okunur bağlanır; `data/answers` yalnızca değerlendirme işine bağlanır, **api servisine bağlanmaz**.
- `data/` hiçbir imaja kopyalanmaz (`.dockerignore`).
- HMAC anahtarı Docker secret olarak verilir (`secrets/hmac_key`, `make secret` ile üretilir).
- Ağır offline işler (keşif, öznitelik çıkarma) Docker Desktop bellek sınırından etkilenmemek için varsayılan olarak **host'ta** (`uv run ueba ...`) çalıştırılır; Compose yolu da çalışmalıdır.

## 3. Pipeline

### 3.1 Ingestion ve pseudonymization
- CSV → aylık bölümlenmiş Parquet, ortak şema: `events(id, ts, user_pseudonym, pc_pseudonym, event_type, channel, details)`.
- Takma ad: `HMAC-SHA256(key, kimlik)`, ilk 16 hex karakter. Kapsam: kullanıcı ID, kişiye atanmış PC, e-posta adresleri. İç adresler takma adlanır; dış adreslerde yalnızca alan adı açık kalır. LDAP'teki isimler atılır.
- http: yalnızca `domain`, `kategori`, `uzantı sınıfı` (exe / arşiv / belge / diğer). Ham URL yolu ve içerik atılır.
- `config/domain_categories.csv`: 475 alan adı için kategori (alan adının kendisine bakılarak hazırlandı) — **kullanıcı tarafından onaylandı** (`rules.domain_categories_approved: true`). Kural 6 sinyali yalnızca `cloud_file_sharing, image_hosting, remote_access, leak_site, keylogger_tools, torrent_piracy` kategorilerinden gelir (`rule6_signal` sütunu). `competitor_defense` sinyalden çıkarıldı (veri setine özgü); `job_search` kural sinyali değildir, yalnızca Isolation Forest özniteliğidir (`f_job_visits`).
- Takma adlı veri hâlâ kişisel veridir. Anahtar rotasyonu eski ve yeni takma adlar arasındaki bağı koparır; bunu README'ye yaz.

### 3.2 Öznitelikler (kayan 24 saat)
Pencere = (t − 24 saat, t]. Öznitelikler:

| Kanal | Öznitelik |
| --- | --- |
| logon | mesai dışı oturum sayısı, farklı PC sayısı, başkasına atanmış PC'de oturum sayısı, eşzamanlı çoklu PC |
| device | USB takma sayısı, mesai dışı USB takma |
| file | dosya erişim sayısı, çıkarılabilir ortama kopyalama sayısı (veya vekili) |
| email | dış e-posta sayısı, dış ek boyutu (MB), yeni dış alıcı sayısı |
| http | toplam ziyaret sayısı (`http`), daha önce görülmemiş alan adı sayısı, sinyal kategorilerindeki ziyaret sayısı (`signal_visits`), sinyal kategorisinde daha önce görülmemiş alan adı sayısı (`new_signal_domains`), iş arama kategorisi ziyaret sayısı (`job_visits`, yalnızca IF girdisi); yükleme/indirme kaynakta yok |

- **Mesai dışı** kişiseldir: kullanıcının o güne kadarki (gün < d, genişleyen pencere) **Logon ve Logoff** saatlerinin 5.–95. yüzdelik dilimi dışı (bilinçli sapma, bkz. 11). Geçmişi 30 günden kısa kullanıcıda 08:00–18:00.
- **Hesaplama stratejisi (karar):** Çevrimdışı değerlendirmede öznitelikler **saatlik ızgarada** hesaplanır (her kullanıcı × her tam saat). Bu, 1.000 kullanıcı × 17 ay için yaklaşık 12 milyon satırdır ve DuckDB pencere fonksiyonlarıyla yapılır. Canlı replay'de aynı tanımlar olay geldikçe artımlı güncellenir ve skorlar en az her simüle saat başında, ayrıca bir kural tetiklendiğinde hesaplanır. **Parite testi:** aynı 3 günlük dilimde batch ve artımlı sonuçlar eşit olmalıdır.
- **Look-ahead yasaktır.** Bir t anındaki hiçbir öznitelik, baseline veya skor t'den sonraki veriye bağlı olamaz (test: gelecekteki olayları sil/değiştir, geçmiş değerler değişmemeli).

### 3.3 Baseline
- Medyan ve MAD. Robust z = (x − medyan) / max(1,4826 × MAD, ε). ε config'te.
- Kullanıcının kendi geçmişi, **aynı saat dilimindeki** önceki pencerelerden: kısa (30 gün) ve uzun (90 gün). Kendisi hariç.
- Seyrek öznitelikler (USB, dış yükleme vb.): ek ikili öznitelik "son 90 günde hiç görülmedi ama şimdi görüldü".
- Peer: **KARAR (Faz 0 onayı)** zincir: departman+rol → functional_unit+rol → team → tüm şirket. Bir seviyedeki grup < 10 kişiyse bir sonraki seviyeye geçilir. LDAP görüntüsü: t'nin bir önceki ayı.
- Cold start: geçmişi < 30 gün olan kullanıcı yalnızca peer baseline ile skorlanır.
- Zehirlenme koruması (**KARAR, Faz 2; Faz 3 düzeltmesi**): gün gün sıralı döngü. d günü baseline'ı yalnızca d−1'e kadar olan veriyle hesaplanır; günlük en yüksek riski eşiği aşan önceki kullanıcı-günleri baseline penceresine girmez (maskelenir). Eşik sabit 50 değil, **etkin eğitim dönemindeki günlük en yüksek risk dağılımının %99'udur** (`calibration.poison_percentile`), iki geçişle uygulanır: (1) maskesiz puanlama → eşik, (2) bu eşikle maskeli puanlama. Hedef maskelenen kullanıcı-gün payı ≈ %2; %30'dan fazla maskelenen kullanıcı sayısı raporlanır.

### 3.4 Kural motoru
Her kural bir kanıt üretir: `taban puan × güven × (1 / n)`; n = aynı kuralın 24 saat içindeki tetiklenme sırası. "Yüksek hacim" ve "toplu" eşikleri: uzun pencere robust z ≥ 3 **ve** mutlak taban (config).

| # | Kural | MITRE* | Puan | Güven |
| --- | --- | --- | --- | --- |
| 1 | Kişisel mesai dışı oturum | T1078 (bağlam) | 5 | 0,5 |
| 2 | Eşzamanlı çoklu cihaz oturumu | T1078 | 10 | 0,5 |
| 3 | Başkasına atanmış PC'de oturum | T1078 | 20 | 0,8 |
| 4 | Mesai dışı USB takma | T1052.001 | 20 | 0,8 |
| 5 | USB oturumu içinde yüksek hacimli dosya erişimi (uyarlandı, bkz. 11) | T1052.001, T1074 | 35 | 1,0 |
| 6 | Sinyal kategorisinde (bulut/dosya paylaşımı, görüntü barındırma, uzaktan erişim, sızdırma sitesi, keylogger, torrent) daha önce görülmemiş dış alana erişim (yükleme ayrımı yok) | T1567 | 25 | 0,8 |
| 7 | Yüksek hacimli dış e-posta (toplam e-posta boyutu) | T1048.003 | 20 | 0,8 |
| 8 | _(katalogdan çıkarıldı; bkz. 11. Sınırlılıklar. Ablation numaraları değişmez.)_ | – | – | – |
| 9 | Yeni dış alıcıya toplu e-posta | T1048.003 | 25 | 1,0 |

**Kural tanımları (Faz 2, KARAR):**
- Öznitelik bazlı ε (Faz 3): seyrek sayaçlar için `baseline.epsilon` (file, file_usb = 5, eğitim dönemindeki sıfır olmayan 24 saatlik değerlerin medyanı; email_ext_mb = 0,1). Kural 5 mutlak tabanı da kural 7 ve 9 gibi yalnızca doğrulamada, etiketsiz yüzdelikle ayarlanır. MAD = 0 iken z = x/ε olduğundan "yüksek hacim" koşulu fiilen x ≥ 3ε ve mutlak tabana iner; bu durumun payı raporlanır.
- Kural 1: saatlik dilimde ≥ 1 kişisel mesai dışı Logon. Mesai dışı sınırları, kullanıcının o güne **kadar** (gün < d) Logon saatlerinin 5.–95. yüzdelik dilimidir (genişleyen pencere; eğitim dönemi sabit dağılımı t'den sonraki veriyi içereceği için look-ahead olurdu); geçmişi < 30 gün ise 08–17 saatleri.
- Kural 2: Logon anında aynı kullanıcının başka (paylaşılan olmayan) bir PC'de açık oturumu var (o PC'deki son oturum olayı Logon ve ≤ `session_max_hours`). Paylaşılan PC'ler dışlanır.
- Kural 3: yalnızca olağan PC kümesi 1–3 PC olan (boş küme = dolaşan kullanıcı, pasif) ve ≥ 30 oturum günü geçmişi olan kullanıcılarda; Logon edilen PC kullanıcının olağan kümesinde değil, **kullanıcı bu PC'yi daha önce hiç kullanmadı** (ilk Logon) **ve** PC başka bir kullanıcının olağan kümesinde. Olağan küme = o güne kadar oturum günlerinin ≥ %10'unda kullanılan PC'ler (genişleyen pencere). Paylaşılan PC'ler (o güne kadar ≥ 50 farklı kullanıcı) dışlanır. Kuralın pasif kaldığı kullanıcı sayısı raporlanır.
- **Mesai dışı (kural 1, 4):** dağılım Logon ve Logoff saatlerinden oluşur (`features.bounds_events`); yalnızca Logon kullanılırsa p95 öğle saatine düşer ve gün içi USB takmaları mesai dışı sayılır. **KARAR GEREKİR (onay):** şartname "giriş saati" diyor.
- Kural 4: saatlik dilimde ≥ 1 mesai dışı USB takma.
- Kural 5 (uyarlandı): saatlik dilimde ≥ 1 USB oturumu (Connect–Disconnect) içindeki dosya erişimi **ve** 24 saatlik sayı ≥ mutlak taban **ve** kişisel uzun pencere robust z ≥ 3. Yalnızca file logu olan kullanıcılarda çalışır (o ana kadar ≥ `file_rule_min_prior_events` dosya olayı); kapsam sınırı raporlanır.
- Kural 7: saatlik dilimde dış alıcılı ekli e-posta **ve** 24 saatlik dış alıcılı e-postaların toplam boyutu ≥ taban **ve** uzun z ≥ 3. Kural 9: saatlik dilimde ≥ 1 yeni dış alıcı alan adı **ve** 24 saatlik yeni dış alıcı sayısı ≥ taban **ve** uzun z ≥ 3 (dış alıcı çözünürlüğü alan adıdır; adres atıldı).
- Kural 6: saatlik dilimde sinyal kategorisinde ilk kez görülen (kullanıcı, alan adı) çifti. Kural 7 ve 9 mutlak tabanları yalnızca **doğrulama döneminde ve etiketsiz ölçütle** (doğrulama dönemindeki sıfır olmayan 24 saatlik değerlerin yüzdeliği; `ueba tune-floors`) ayarlanır.
- Uzun z yoksa (geçmiş < 30 gün) peer z kullanılır. n = kuralın son 24 saat içindeki (bu dahil) tetiklenme sayısı.
\*MITRE numaraları teyit edilmedi; katalogda `mitre_verified: false` olarak tut. Kurallar genel davranışı tanımlar, CERT senaryolarına birebir yazılmaz. Puanlar sabittir; doğrulamada yalnızca karar eşikleri ayarlanır.

### 3.5 Anomali motoru
- Tek Isolation Forest (scikit-learn). Girdi: her öznitelik için 4 değer (kısa z, uzun z, peer z, yenilik bayrağı). Ham sayılar girmez.
- Eğitim (**sapma**, bkz. 11): yalnızca etkin eğitim dönemi (eğitim dönemi − ilk 90 gün ısınma = 2010-04-02..2010-10-31, 213 gün); cevap anahtarı eğitimde kullanılmadığından insider saldırı pencereleri **çıkarılmaz** (denetimsiz eğitim, ≈ %0,3 kirlilik). Girdi: öznitelik başına 4 değer (kısa z, uzun z, peer z, yenilik); eksik değerler soğuk başlangıçta peer z'ye, yoksa 0'a tamamlanır; z değerleri ±20'ye kırpılır.
- Skor → **doğrulama dönemi** skor dağılımına göre yüzdelik q ∈ [0,1] (ECDF). Önce maskesiz doğrulama skorlarıyla başlangıç ECDF'i kurulur; maskeli döngü bu ECDF ile çalıştırılıp doğrulama skorlarından **bir kez yeniden kalibre edilir**, sonra sabittir. Kalibrasyon (kronik sönüm c'si ve zehirlenme eşiği dahil) **her seed için ayrı** yapılır (`ueba calibrate --seed N`); deneylerde 5 seed (ortalama ± std), canlıda seed sabit.
- Her model `model_registry` tablosuna sürüm, parametre, eğitim aralığı ve seed ile yazılır; her alarm model sürümünü taşır.

### 3.6 Birikimli risk
Kanıt başına p_e (3.4). İki birikim sayacı (Δ = son güncellemeden geçen süre):

```
B_hızlı(t) = B_hızlı(t−Δ) · 2^(−Δ/72 saat) + Σ p_e
B_yavaş(t) = B_yavaş(t−Δ) · 2^(−Δ/14 gün)  + Σ p_e
B(t)       = max(B_hızlı, λ · B_yavaş),   λ = 0,4
A(t)       = 30 · clip((q_max − 0,95) / 0,05, 0, 1)      q_max = son 24 saatin en yüksek q'su
D          = min(1,4; 1 + 0,10 · (k − 1))                 k = son 72 saatte kanıt üreten farklı kanal sayısı
Risk(t)    = min(100, (B(t) + A(t)) · D)
```

**Sapma — kronik kural sönümü (Faz 3):** bir kullanıcı için kuralın kanıt puanı ek olarak `1 / (1 + g / c)` ile çarpılır; g = kullanıcının o kuralı **önceki 30 günde** tetiklediği gün sayısı (bugün hariç), c = `risk.chronic_c`. c, doğrulamada etiketsiz seçilir: ızgaradaki en büyük (en zayıf sönümlü) c ki doğrulama dönemi günlük risk ≥ orta eşik kullanıcı sayısının medyanı bütçeyi (günde 5) aşmasın; hiçbiri sağlamıyorsa en küçük c. `risk.chronic_damping: false` ile kapatılır (ablation).
Kanallar: logon, device, file, email, http. Başlangıç eşikleri: orta 50, kritik 80 (doğrulamada alarm bütçesine göre ayarlanır). İK katsayısı ana formülde **yoktur**.

### 3.7 Açıklanabilirlik
Alarm kartı: (1) kural kanıtları (kural, zaman, puan), (2) SHAP TreeExplainer ile Isolation Forest'a en çok katkı veren 3 öznitelik, (3) bu özniteliklerin gerçek değeri, kişisel medyanı ve peer medyanı. "X kat" oranı baseline'dan gelir, SHAP'tan değil. Hiçbir sayı elle yazılmaz.

## 11. Sınırlılıklar ve veriye bağlı uyarlamalar
- **Kural 8 çıkarıldı:** `http.csv`'de indirme/uzantı bilgisi yok (yalnızca 6 web uzantısı, etkinlik sütunu yok); çalıştırılabilir indirme http'den çıkarılamaz. Katalog 8 kuraldır; ablation numaraları aynı kalır.
- **Ayrılma riski izleme listesi (ilk test koşusundan sonra eklendi; risk skorunun dışında):** son 3 günün her birinde USB kullanımı varken USB takılması ve son 30 günde kariyer sitesi ziyaretinin kişinin kendi normalinin en az 4,2 katına çıkmış olması (`config/watchlist.yaml`, `ueba.watch`). Alarm, vaka veya otomatik eylem üretmez. Aynı koşul risk skoruna kural 10 olarak da denendi (35 ve 50 puan, tekrar sönümü açık/kapalı; `reports/faz4/kural10_puan_denemesi/`), yanlış vaka artışı nedeniyle skora alınmadı. Koşul ve eşik test ölçümünden önce sabitlendi; test sonucu sonradan eklenen bir ölçüm olarak ayrı raporlanır (`reports/faz4/izleme_listesi.json`).\n- **Kural 10 (ilk test koşusundan sonra eklendi):** USB takma, son 3 günün her birinde USB kullanımı ve son 30 günde kariyer sitesi ziyaretinin kişinin kendi normalinin en az 4,2 katına çıkması (puan 35, güven 0,8; `rules/surge.py`). Eşik doğrulama dağılımından etiketsiz alındı; aday seçimi doğrulama döneminde yapıldı, eğitim dönemi kontrol olarak kullanıldı. Test sonucu bu kuralla ikinci koşudur ve raporda böyle belirtilir.
- **Denenen ve bırakılan kural 10-11 (2026-12-15).** İlk test koşusunda senaryo 2'nin hiçbir kullanıcısı yakalanmadı; teşhis test sonuçları görüldükten sonra yapıldı. Kullanıcı kararıyla iki ek kural denendi: 10 (iş arama ziyaretinde kişisel normuna göre artış; taban = doğrulama p99, z ≥ 3) ve 11 (aynı artış sürerken USB takma). Kural, cevap anahtarına bakılmadan yalnızca kamuya açık senaryo tanımına ve etiketsiz dağılımlara dayanarak yazıldı; yalnızca eğitim ve doğrulama dönemlerinde ölçüldü (test koşulmadı). Sonuç: doğrulamadaki 10 kötü niyetli kullanıcının (senaryo 2'den 4) hiçbirinde kural 10 veya 11 tetiklenmedi; aktör recall 5/10'da kaldı, senaryo 2 0/4, günlük yanlış vaka 0,80 → 0,83. Kural 10 doğrulama döneminde 121, kural 11 ise 13 masum kullanıcıda tetiklendi. Yarar sağlamadığı için kural katalogundan çıkarıldı; ilk (8 kurallı) test koşusu esas alınmaya devam eder. Kayıtlar: `reports/faz4/kural10_11_denemesi/` (yama, doğrulama sonuçları, loglar). Doğrulama üzerinde başka kural varyantı aranmadı (doğrulamaya uydurma riski).
- **Kural 5 uyarlandı:** `file.csv`'de kopyalama bayrağı yok ve olayların %99,2'si zaten USB oturumu içinde; kural USB oturumu içindeki dosya erişim hacmini kullanır ve yalnızca file logu olan (264 / 1000 kullanıcının file olayı var, 254'ü kurala uygun) kullanıcıda çalışır.
- **Kural 6** kategori listesi onaylandığı için açıktır (`rules.domain_categories_approved: true`); **kural 3** yalnızca olağan PC kümesi ≤ 3 olan kullanıcılarda aktiftir.
- Dış e-posta alıcısı yalnızca alan adı düzeyinde bilinir; iç adresler kullanıcıya bağlanmaz.
- Sayaçlar (24 saatlik pencere) seyrek olduğundan MAD sıklıkla 0'dır; ε özniteliğe göre config'te (`baseline.epsilon`).
- **Şartnameden bilinçli sapmalar (Faz 2–3 onayı):**
  1. *Mesai dışı sınırı:* şartname "giriş saati dağılımı" diyor; yalnızca Logon saatleri kullanılınca p95 öğle saatine düşüp gün içi USB takmalarını "mesai dışı" saydığı için Logon+Logoff saatleri kullanılır (`features.bounds_events`). Dağılım, look-ahead olmaması için eğitim dönemi sabit dağılımı yerine genişleyen pencereyle (gün < d) hesaplanır.
  2. *Isınma:* yeni alan adı / yeni alıcı gibi yenilik öznitelikleri ilk aylarda yapaydır; ilk 90 gün (2010-01-02..2010-04-01) model eğitiminden ve değerlendirmeden hariçtir (baseline hesabında kullanılır). **Etkin eğitim süresi 213 gün (≈ 7 ay)**.
  3. *Etiketsiz eğitim:* cevap anahtarı eğitimde kullanılmaz; saldırı pencereleri eğitimden çıkarılmaz.
  4. *Kalibrasyon:* q, eğitim yerine doğrulama dönemi dağılımına göre (örneklem dışı), maskeli döngünün skorlarından bir kez yeniden kalibre edilerek ve seed başına hesaplanır.
  5. *z kırpma ve D:* IF girdisinde z ±20'ye kırpılır; son 72 saatte kanıt yoksa çeşitlilik katsayısı D = 1.
  6. *Kronik sönüm ve zehirlenme eşiği:* bkz. 3.3 ve 3.6; ikisi de şartname formülüne/eşiğine sapmadır, doğrulamada etiketsiz ayarlanır.
- **Kural 7** ek boyutunu değil, dış alıcılı e-postanın **toplam** boyutunu (`size`) kullanır; kaynakta ek boyutu yoktur.
- **Kategori listesi** alan adlarına bakılarak hazırlandı, ancak kamuya açık CERT senaryo açıklamalarından (ör. sızdırma sitesi, iş arama, keylogger) etkilenmiş olabilir; bu nedenle sinyal kategorileri sınırlandı (`competitor_defense` çıkarıldı, `job_search` yalnızca IF) ve kural 6 için yalnızca bulut/uzaktan erişim varyantı ablation'a eklendi.
- **Zehirlenme maskesi:** IF eğitim özellikleri maskesiz baseline ile (Faz 2 çıktısı) üretilir; Faz 3 puanlama döngüsünde günlük en yüksek riski zehirlenme eşiğini (etkin eğitimdeki günlük en yüksek riskin %99'u, bkz. 3.3) aşan önceki kullanıcı-günleri baseline penceresinden çıkarılır.
- **Yeniden kimliklendirme (`/admin/reidentify`) tasarım olarak tanımlandı, bilinçli uygulanmadı:** takma ad HMAC ile üretilir ve ham kimlik eşlemesi saklanmaz, bu yüzden uç çalışamaz. Gerçek bir sistemde yalnızca yetkili rolle, çift onayla, gerekçe girilerek, tek kullanıcı için ve `audit_log`'a yazılarak çalışması gerekir.
- **Ayrıcalıklı hesap sınıfı** LDAP unvanlarından türetilmiş bir vekildir; gerçek ortamda IAM/PAM kaynağından gelmelidir. Servis ve nöbetçi hesapları veride yoktur (`SecurityGuard` nöbetçi vekili olarak alındı).
- Dashboard yalnızca takma adları gösterir; kimlik doğrulama yoktur (rol `X-Role` başlığıyla seçilir) ve yalnızca demo içindir.

## 4. Politika motoru (SOAR)

| Mod | Davranış |
| --- | --- |
| SHADOW (varsayılan) | Hiçbir eylem uygulanmaz; "engellenecekti" olarak kaydedilir |
| ASSISTED | Orta riskte MFA talebi; kritik riskte analist onaylı engelleme. Analist 30 dk (olay saati) yanıtlamazsa engelleme yapılmaz, MFA talebine düşülür ve vaka "yanıtsız kritik" işaretlenir |
| AUTONOMOUS | Aşağıdaki 6 koşulun **hepsi** sağlanırsa otomatik engelleme |

Otonom koşullar: (1) risk ≥ kritik eşik, (2) en az bir yüksek güvenli (1,0) kural kanıtı **ve** son 24 saatte q ≥ 0,99, (3) son 72 saatte ≥ 3 farklı kanal, (4) hesap sınıfı "normal kullanıcı" (servis, yönetici, nöbetçi için hep analist onayı), (5) saatte en fazla 2 otonom engelleme, (6) global kill switch kapalı.

- Eylemler `ActionAdapter` arayüzünün arkasında: `require_mfa`, `revoke_sessions`, `disable_account`. Yalnızca `MockAdapter` yazılır (eylemi DB'ye kaydeder). Idempotency anahtarı: hash(vaka, eylem, gün).
- Hesap askıya alma ve MFA geri alınabilir; oturum sonlandırma geri alınamaz, yalnızca telafi edilebilir. Dokümanda böyle yaz.
- Aynı kullanıcının alarmları tek vaka altında birleşir.
- Yanlış pozitif geri bildirimi global eşiği değiştirmez: `feedback_labels` kaydı + kullanıcı/kural bazlı süreli bastırma (varsayılan 7 gün).
- İtiraz: engellenen kullanıcı kararı insan incelemesine gönderebilir (`appeals`), gerekçe ve kanıt listesi gösterilir.
- Yeniden kimliklendirme yalnızca yetkili rolle, gerekçe girilerek, tek kullanıcı için ve `audit_log`'a yazılarak yapılmalıdır (gerçek sistem gereksinimi; bu projede uygulanmadı, bkz. 11).

**Faz 5 uygulaması (KARAR/varsayımlar):**
- Politika eşikleri `config/policy.yaml` (Faz 4 dondurmasından sonra eklendi; `config/default.yaml` değişmedi): orta/kritik risk eşiği **yalnızca doğrulama döneminde ve etiketsiz** türetilir (`ueba policy-thresholds`): orta = günlük risk ≥ eşik olan kullanıcı sayısının medyanı ≤ 5 olan en küçük eşik (48), kritik = medyan ≤ 1 (60). Hesap sınıfı LDAP rolünden eşlenir (`account_classes`, rol listesi `reports/faz6/ldap_roles.csv`): `admin` = ITAdmin; `manager` = Manager, Director, VicePresident, President, ChiefEngineer, LabManager, AssemblySupervisor; `on_call` = SecurityGuard (nöbetçi vekili); servis hesabı yok. Normal olmayan tüm sınıflar için otonom engelleme yoktur, her zaman analist onayı gerekir. **Gerçek ortamda ayrıcalık iş unvanı listesinden değil IAM'den gelmelidir.**
- SHADOW kaydı: motor AUTONOMOUS mantığını değerlendirir ama hiçbir eylem uygulamaz; `would_apply` (altı koşul sağlandı) veya `would_request_approval` (koşul sağlanmadı) ve orta riskte `would_apply` (MFA) olarak yazar. ASSISTED/AUTONOMOUS aynı sinyal akışında simüle edilir (analist yanıtlamaz).
- Vaka: kullanıcı başına tek açık vaka; risk ≥ orta eşikte açılır, 72 saat orta eşiğin altında kalınca kapanır. Alarm: ilk alarm, seviye yükselişi veya yeni kural kanıtı geldiğinde; her alarm model sürümünü ve kanıtı taşır. SHAP kartı isteğe bağlı üretilir (`explain.alert_card`), replay'de saklanmaz.
- Eylemler yalnızca `MockAdapter` ile (`adapter_calls` tablosu); `require_mfa` ve `disable_account` geri alınabilir, `revoke_sessions` geri alınamaz (yalnızca telafi edilebilir) ve otomatik yolda kullanılmaz. Idempotency anahtarı: hash(vaka, eylem, gün). Kill switch açıkken tüm eylemler `skipped_kill_switch` olarak kaydedilir, onay reddedilir.
- Denetim izi: `audit_log` hash zincirlidir (her kayıt önceki özeti içerir; değişiklik `verify_audit_chain` ile yakalanır). Rol modeli: analyst / reviewer / auditor / admin (`X-Role` başlığı; kimlik doğrulama kapsam dışı).
- Replay: dondurulmuş config ve modelle, iki saatle (olay saati, sistem saati) saat saat ilerler. Tam veride olay-olay Python motoru ~32 M olay için pratik olmadığından replay, `FeatureEngine` ile eşitliği parite testiyle kanıtlanmış toplu öznitelikleri aynı `ScoringCore`'a (canlı yolun kullandığı kod) verir. Dashboard demosu için kaydedilmiş replay üzerinde bir **imleç** vardır: `/replay/{start,pause,resume,seek}` olay saatini hızla (1x = saniyede 1 olay saati, 10x, 50x, max) ilerletir; `/stream` (SSE) imleci geçen alarm ve eylemleri yayar; `/replay/clock` iki saati ayrı verir. Puanlama bu uçlarda yeniden yapılmaz.
- Veritabanı: `db/schema.sql` (PostgreSQL; `events` aylık bölümlü) ve test için SQLite ikizi aynı DDL'den üretilir; JSON alanları TEXT'tir. Karar (Faz 5 onayı): `events`, `user_features`, `user_baselines`, `peer_baselines` tabloları şemada vardır ama **doldurulmaz**; demo için yalnızca günlük kullanıcı risk serisi (`user_risk_daily`), vaka kanıt pencereleri (`case_risk_hourly`, `case_evidence`), SHAP alarm kartı (`alert_cards`) ve baseline özeti (`baseline_summary`) doldurulur (`ueba demo-load`).

**Kimlik sistemi entegrasyonu (KARAR, 2026-12-14; "yalnızca `MockAdapter`" maddesinin yerini alır):**
- `KeycloakAdapter`, kurgusal şirketin kimlik sistemi olan Keycloak'ta (Compose servisi, dev modu, yalnızca demo) gerçek işlem yapar: MFA iste = `CONFIGURE_TOTP` zorunlu eylemi, dondur = `enabled=false`, oturum sonlandır = `logout`, geri aç = `enabled=true` ve bekleyen MFA kurulumunu kaldır. Kodda varsayılan `MockAdapter`'dır; Compose `UEBA_ADAPTER=keycloak` ile çalışır. Keycloak çağrısı başarısızsa eylem "uygulandı" yazılmaz (502).
- Hesaplar takma adla, istek üzerine oluşturulur; parola `DEMO_USER_PASSWORD` ortam değişkenidir (yalnızca demo).
- Analist vaka sayfasından elle MFA isteyebilir, hesabı dondurabilir ve geri açabilir (`GET/POST /cases/{id}/account`). SHADOW modunda ve kill switch açıkken MFA ve dondurma reddedilir; geri açma her zaman serbesttir.
- Analistin MFA isteği açık oturumları da kapatır (step-up: hemen yeniden giriş ve ikinci faktör; kurulu değilse ilk girişte TOTP kurulumu). Otomatik yoldaki MFA oturum kapatmaz. Portal hesabı, analist vakayı ilk açtığında hazırlanır.
- Dondurma ve onaylanan engelleme açık oturumları da sonlandırır (geri alınamaz; yalnızca analist eylemiyle, otomatik yolda değil).
- API gerçek hesap kapatabildiği ve rol başlığına güvendiği için Compose portları yalnızca 127.0.0.1'e açılır.

**Olay zaman çizelgesi (KARAR, 2026-12-14; "`events` doldurulmaz" kararının yerini alır):** `ueba demo-events` her vakanın (açılıştan 48 saat önce .. son sinyal) takma adlı olaylarını `data/parquet`'ten `events` tablosuna kopyalar (`db/demo/30_demo_events.sql.gz`). Puanlama ve modeller değişmez. `GET /cases/{id}/events` replay saatinden sonrasını döndürmez; sıradan web, dosya ve iç e-posta olayları saatlik gruplanır.

**Kullanıcı profili (KARAR, 2026-12-14):** `ueba demo-profiles` LDAP görüntülerini, aylık PC kullanımını ve aylık etkinlik toplamlarını `profile_*` tablolarına yazar (`db/demo/40_demo_profiles.sql.gz`). `GET /users/{pseudonym}/profile` yalnızca replay saatinin ayından önceki ayları okur; günlük risk serisi de replay gününden öncesiyle sınırlıdır. Grup kıyası ekip (yoksa departman) medyanıdır ve yalnızca gösterim içindir; puanlamaya girmez.

**Genel bakış ve replay tutarlılığı (KARAR, 2026-12-14):** `GET /overview` açık/kritik vaka sayıları, son 30 günün riskli kişi trendi, en riskli kişiler, en sık tetiklenen kuralları replay saatine göre verir; canlı SSE akışı ayrı sayfa değil bu ekranda bir paneldir (dashboard açılış ekranı). Vaka listesi, vaka detayı, zaman çizelgesi ve alarm kartı da vakayı replay saatindeki haliyle gösterir; kayıtlı son durum saatinden önce görünmez.

**Giriş ve roller (KARAR, 2026-12-14; "kimlik doğrulama yok, `X-Role` başlığı" sınırlılığının yerini alır):**
- SOC personeli Keycloak'ın çalışanlardan ayrı `soc` alanında oturum açar (OIDC code + PKCE, kodu API takas eder, tarayıcıda yalnızca HttpOnly oturum çerezi). `UEBA_AUTH=keycloak` iken rol ve olay saati istemci başlıklarından alınmaz; `/health` ve `/auth/*` dışındaki uçlar oturum ister. Kapalıyken (testler) başlıklar geçerlidir.
- Üç rol: `analyst` (SOC analisti: inceleme, geri bildirim, müdahale, itiraz kaydı), `admin` (SOC yöneticisi: ek olarak mod, kill switch, itiraz kararı, yetkili hesap engelleme), `auditor` (salt okuma + denetim izi). Demo hesapları: `analist`, `yonetici`, `yonetici2`, `denetci`.
- Normal olmayan hesap sınıflarını yalnızca SOC yöneticisi dondurabilir veya engellemesini onaylayabilir. Engellemeyi uygulayan kişi o engelin itirazını karara bağlayamaz (ikinci yönetici hesabı bunun içindir).
- Giriş ve çıkış denetim izine yazılır. Oturumlar API belleğindedir.
- Ekranlar role göre: analist (genel bakış, vakalar, profil, itirazlar); SOC yöneticisi (ek olarak denetim izi); denetçi (açılışta denetim izi; genel bakış, vakalar, profil, itirazlar; hepsi salt okuma, replay denetimi ve bildirim yok). Denetçinin yazma istekleri API'de reddedilir.
- Geri açma, dondurmayla aynı yetkiyi ister: yöneticinin dondurduğu veya yetkili hesabı analist açamaz; açık itiraz varken hesap yalnızca itiraz kararıyla açılır.

**Kademeli müdahale (KARAR, 2026-12-14; dashboard için mod seçiminin yerini alır):** ekranda mod seçimi ve Politika sayfası yoktur. Orta risk (≥ 48): yalnızca vaka, analist bakar. Kritik (≥ 60): sistem MFA ister ve analisti uyarır. `auto_freeze_risk` (90, `config/policy.yaml`; tasarım kararı, veriye uydurulmadı; doğrulamada yalnızca 1 kullanıcı ulaştı) ve §4'teki diğer koşullar (güveni 1,0 kural + q ≥ 0,99, ≥ 3 kanal, normal hesap, saatte en fazla 2, kill switch kapalı) birlikte sağlanırsa hesap geçici dondurulur; SOC yöneticisi onaylar (`confirm`) veya geri açar. Diğer tüm dondurmalar insan kararıdır. Analistin elle eylemleri hiçbir modda engellenmez; kill switch yalnızca otomatik önlemleri durdurur.
- Otomatik önlemler API'de, replay **oynarken** ve yalnızca geçilen saatler için çalışır (`ueba.api.automation`); 240 saatten büyük atlamalar ve "max" hız eylem üretmez. Koşullar `case_risk_hourly` ve `case_evidence`'tan hesaplanır (72 saatlik geriye bakış vaka penceresiyle sınırlı). Vaka başına olay günü başına en çok bir otomatik MFA ve bir dondurma. Otomatik yol oturum kapatmaz. Analistin yanlış alarm geri bildirimiyle susturulan kurallar dışında kanıt yoksa otomatik önlem alınmaz.
- Çevrimdışı motor, modlar ve gölge raporu (§4) değişmez; kayıtlı gölge satırları ("would_...") ekranda gösterilmez.

## 5. API ve veritabanı

Uçlar (REST + SSE): `POST /replay/{start,pause,resume,seek}`, `GET /replay/state`, `GET /stream` (SSE: olay ve alarm), `GET /cases`, `GET /cases/{id}`, `POST /cases/{id}/{feedback,appeal,approve,reject}`, `GET /users/{pseudonym}/risk`, `GET/PUT /policy/mode`, `POST /policy/kill-switch`, `POST /admin/reidentify` (uygulanmadı, bkz. 11), `GET /audit`, `GET /health`.

Replay iki saat taşır: **olay saati** ve **sistem saati**; metrikler karıştırmaz. Hız: 1x / 10x / 50x / maksimum (maksimumda arayüz yayını örneklenir).

Tablolar: `events` (aylık partition), `user_features`, `user_baselines`, `peer_baselines`, `users`, `alerts`, `cases`, `incident_actions`, `appeals`, `feedback_labels`, `suppressions`, `model_registry`, `audit_log`.

## 6. Dashboard (React + Vite + TypeScript + ECharts)

Ekranlar: akış kontrolü (başlat/duraklat/hız/tarihe atla, iki saat), canlı SSE terminali, vaka kuyruğu (risk sırası), vaka detayı (alarm kartı + risk eğrisi), **Smart Timeline** (gece girişi → USB → hassas dosya → dış yükleme → "engellenecekti" işareti), mod göstergesi + kill switch + blast radius sayacı, geri bildirim, itiraz/inceleme, denetim kaydı. Analist yalnızca takma adları görür.

**Faz 6 uygulaması:** React + Vite + TypeScript + ECharts; nginx `/api/` isteklerini API'ye iletir (tarayıcı tek kökene konuşur). Ekranlar: genel bakış (canlı SSE akışı dahil), vakalar, vaka detayı (Smart Timeline, kural kanıtları, SHAP alarm kartı, müdahale, geri bildirim, itiraz), kullanıcı profili, itirazlar, denetim izi; üstte iki saatli replay kontrolü. Yalnızca takma adlar görünür. Demo verisi `db/demo/` ile boş bir veritabanı hacminde otomatik yüklenir.

## 7. Değerlendirme

- **Zaman bazlı ayırma (KARAR, Faz 0 onayı):** eğitim 2010-01-02..2010-10-31, doğrulama 2010-11-01..2010-12-31, test 2011-01-01..2011-05-17 (`config/default.yaml` → `periods`). Test döneminde 18 insider aktiftir; 14'ünün saldırısı test döneminde başlar ve ana metriğe girer, 4'ü doğrulamada başlayıp taşar (hedef ≥ ~15 karşılanmadı).
- **Dönem ataması:** insider, `attack_start`'ının düştüğü dönemde sayılır. Başka dönemde başlayıp sonraki döneme taşan saldırıların o dönemdeki günleri o dönemin **ana metriğine girmez** (ne pozitif ne negatif kullanıcı-gün sayılır) ve ayrıca "taşan saldırı" olarak raporlanır (`ueba.evaluation.periods`).
- Eşikler yalnızca doğrulama döneminde ayarlanır; test bir kez koşulur. Test sonuçlarına bakıp parametre değiştirme.
- **Alarm bütçesi:** her gün, risk ≥ orta eşik olan kullanıcılar arasından risk sırasıyla en çok 5 kullanıcı vaka sayılır. Aktör, `[attack_start, attack_end]` aralığında en az bir kez vaka olduysa yakalanmış sayılır.
- **Faz 4 protokolü (KARAR, Faz 3 onayı):**
  - Vaka: gün içindeki en yüksek risk ≥ θ olan kullanıcılar arasından en çok 5'i (sıra: günlük en yüksek risk, eşitlikte günlük en yüksek ham IF skoru, sonra kullanıcı indeksi). θ (alarm eşiği) **yalnızca doğrulamada ve yalnızca bu adımda insider etiketleriyle** seçilir: günlük bütçe 5 altında aktör F1'ini (recall ve aktör precision) en büyüğe çıkaran eşik (eşitlikte yüksek eşik); mimari ve kurallar etiketle değiştirilmez. Her seed ve her varyant için ayrı θ (`config/thresholds.yaml`).
  - Test öncesi dondurma: config, eşikler, model dosyaları, domain kategorileri, TASARIM.md ve kodun SHA-256 özetleri `reports/faz4_donma.md` içine yazılır; `ueba score`/`ueba evaluate` özetler değişmişse çalışmayı reddeder; test değerlendirmesi tek seferliktir (`data/runs/test_evaluated.json` kilidi).
  - Ana metrik: aktör recall @ günde 5 vaka (`attack_start`–`attack_end` aralığında ≥ 1 vaka), 5 seed ortalaması ve ayrıca seed 42; %95 aralık, insider'lar üzerinde 1.000 bootstrap (aynı örneklem tüm seed'lere uygulanır). Ek: 1/3/10 ve 1–20 bütçe eğrisi, ilk tespite kadar gün, vaka ve aktör precision, F1, günlük yanlış pozitif vaka, PR-AUC (kullanıcı-gün), senaryo bazlı recall. Başka dönemde başlayıp teste taşan insider'ların test günleri hem pozitif hem negatif sayımdan çıkarılır; ayrıca raporlanır.
  - Ablation varyantları ana koşunun saklanan dizileri (öznitelik, baseline, zehirlenme maskesi, kural tetikleyicileri, q) üzerinde yeniden birleştirmedir; testi yeniden puanlamaz: (1) en büyük etkin robust z (saatlik, ±20 kırpık), (2) q = 0 ile yalnızca kurallar, (3) ham IF skoru, (4) 0,5·min(100, son 72 saatin kanıt puanı toplamı) + 0,5·100·qmax (sabit ağırlık), (5) λ = 0, (6) tam tasarım, (7) **çalıştırılmadı** (içerik özniteliği tanımsız, content Faz 1'de atıldı), (8) risk × 1,5 eğer kullanıcının son LDAP görüntüsü t'den sonraki 60 gün içindeyse (oracle, sızıntılı), (9) kural 6 yalnızca `cloud_file_sharing, image_hosting, remote_access`, (10) kronik sönüm kapalı.
- Metrikler: bütçe altında aktör recall (ana), precision/F1 (aktör), recall@bütçe eğrisi (günde 1–20), PR-AUC (kullanıcı-gün; accuracy raporlanmaz), günlük yanlış pozitif vaka, tespit gecikmesi (`ilk alarm − attack_start`, olay saati), sızdırma bitmeden yakalanma oranı, gölge mod yanlış engelleme oranı, işlem gecikmesi (ms, sistem saati). Aktör metrikleri 1.000 bootstrap ile %95 güven aralığı, ayrıca senaryo bazlı.
- **Ablation:** (1) robust z eşiği tabanı, (2) yalnızca kurallar, (3) yalnızca Isolation Forest, (4) hibrit basit ağırlıklı toplam, (5) hibrit yalnızca hızlı sayaç (λ = 0), (6) tam tasarım, (7) tam tasarım + içerik öznitelikleri, (8) tam tasarım + oracle İK sinyali. (9) tam tasarım, kural 6 yalnızca bulut/uzaktan erişim kategorileriyle (`cloud_file_sharing, image_hosting, remote_access`). (10) tam tasarım, kronik sönüm kapalı / açık.
- İkinci deney (zaman kalırsa): kullanıcı-ayrık ayırma (%70/%30, insider'lar tabakalı).
- Dürüstlük notları rapora girer: CERT sentetiktir; r4.2 gerçekçi değildir; kullanıcı-gün F1'in düşük çıkması beklenir; kural kataloğunun senaryolara yakınlığı tartışılır.

## 8. Testler ve kabul ölçütleri

`make test` (pytest, 20 GB veri gerektirmeyen küçük sentetik fixture ile) şunları içerir:
1. **No look-ahead:** gelecek olaylar değişince geçmiş öznitelik/baseline/skor değişmez.
2. **Answers guard:** `ueba.evaluation` dışındaki bir modül `answers` yolunu veya yükleyicisini içe aktarırsa test başarısız olur.
3. **Dönem örtüşmesi:** eğitim/doğrulama/test tarih aralıkları kesişmez; ısınma (ilk 90 gün) etkin eğitimin dışındadır.
4. **Parite:** batch ve artımlı öznitelikler 3 günlük dilimde eşit (tolerans 1e-6).
5. **Kural birim testleri** (tablo güdümlü) ve **risk sönümü** (yarı ömür tam 72 saat / 14 gün).
6. **Politika:** 6 otonom koşulun her biri tek başına eksik olduğunda engellemeyi durdurur; kill switch her şeyi durdurur.
7. **Determinizm:** aynı seed, aynı çıktı.
8. **Pseudonymization:** çıktı Parquet ve DB'de ham kullanıcı ID, ham e-posta veya URL yolu yoktur.
9. **Compose smoke:** `docker compose up` sonrası `/health` 200 döner.

## 9. Fazlar ve kapılar

Her faz sonunda **dur**, `reports/` altına kısa bir rapor yaz, kullanıcının onayını bekle.

| Faz | İş | Çıktı / kapı |
| --- | --- | --- |
| 0 | Repo iskeleti, güvenlik/hijyen, veri keşfi, örnek dilim | `reports/faz0_veri_kesfi.md`; dönem tarihleri ve peer grup önerisi, onay |
| 1 | Ingestion, takma adlandırma, Parquet | `data/parquet`, pseudonymization testi |
| 2 | Öznitelik, baseline, peer, kural kataloğu | öznitelik tablosu, kural testleri, parite testi |
| 3 | Isolation Forest, kalibrasyon, risk motoru, SHAP | model_registry, kullanıcı risk zaman serileri |
| 4 | Değerlendirme, ablation, eşik/bütçe ayarı | `reports/sonuclar.md` + tablolar, güven aralıkları |
| 5 | Replay, politika motoru, mod ve korumalar, vaka yapısı | gölge mod raporu, denetim izi |
| 6 | Dashboard, itiraz ekranı, README, demo | `docker compose up` ile çalışan demo |

Faz 0–4 projenin akademik çekirdeğidir; zaman daralırsa dashboard sadeleştirilir, değerlendirme kısılmaz.

## 10. Faz 0 sonrası verilecek kararlar
- ~~Dönem sınır tarihleri~~ — karar verildi (bölüm 7).
- ~~Peer grup tanımı~~ — karar verildi (bölüm 3.3).
- ~~LDAP görüntüsü~~ — karar verildi (bölüm 1).
- Domain kategori listesi.
- Şema farkları nedeniyle uyarlanan öznitelik ve kurallar (kural 5, kural 8).
- Paylaşılan / çok-PC'li kullanıcı ele alınışı (kural 2–3).
