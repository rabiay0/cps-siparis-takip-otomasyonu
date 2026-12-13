# CPS Sipariş Takip Otomasyonu

> **EN:** A Python/Selenium bot that logs into a retailer's supplier portal, reads the production-step calendar (11 milestones) of every order, fills in missing planned dates by counting back from the shipment date, confirms milestones whose planned date has passed, and writes a colour-coded Excel report. Built during a supply-chain internship.

Tedarikçi portalındaki CPS (sipariş takip) ekranını elle güncellemek; her sipariş, her komponent ve 11 üretim adımı için tek tek tıklamak demekti. Bu bot aynı işi kurallara göre, her çalıştırmada aynı şekilde yapar ve yaptığı her şeyi kayda geçirir.

**Bu depo şirket verisi içermez:** portal adresi, kullanıcı bilgileri ve sipariş verileri yalnızca yerel ayar dosyasında ve çalışma çıktılarında bulunur; hiçbiri depoya eklenmez.

## Projenin hikâyesi

Bu proje bana verilmiş bir görev değildi. Uzun dönem stajım sırasında tedarik zinciri ekibinin her gün saatlerini portalda aynı tıklamaları tekrarlayarak geçirdiğini gördüm ve bu yükü azaltmak için kendi isteğimle başladım.

- **Gözlem ve analiz:** Ekibin sipariş takibini nasıl yaptığını izledim; hangi adımların tekrarlandığını ve nerede hata yapıldığını not ettim.
- **Kullanıcılarla görüşme:** İşi yapan kişilerle konuşarak hangi tarihlerin nasıl girildiğini, hangi kuralların yazılı olmadığı halde uygulandığını öğrendim.
- **Portalın haritasını çıkarma:** Ekranların, menülerin ve takip tablosunun yapısını taslak olarak çıkardım; botun akışını bu taslağa göre tasarladım.
- **Geliştirme:** Kodu staj görevlerimin dışında, mesai saatleri haricinde yazdım ve gerçek kullanımda karşılaştığım sorunlara göre sürüm sürüm geliştirdim.

Otomasyonu bu proje sırasında öğrendim; karşılaştığım her portal davranışı (aşağıdaki tabloda) bir sonraki sürümün tasarımını belirledi.

## Ne yapıyor?

1. Portala giriş yapar ve CPS sipariş listesini açar (liste bir iframe içinde olsa bile bulur).
2. İsteğe bağlı olarak listeye ürün grubu filtresi uygular.
3. Her siparişin takip tablosunu okur: her **komponent × adım** için planlanan (PL) ve gerçekleşen (GE) tarihler.
4. Eksik PL tarihlerini **sevkiyat (yükleme) tarihinden geriye sayarak** hesaplar ve yazar.
5. Planlanan tarihi gelmiş ama gerçekleşeni girilmemiş adımları **"Onaylandı"** durumuna alır ve GE tarihini yazar.
6. Her yazma işleminden sonra tabloyu yeniden okuyarak kaydın gerçekten oluştuğunu doğrular.
7. Sonuçları renk kodlu bir Excel raporuna yazar.

```mermaid
flowchart LR
    A[Giriş] --> B[Sipariş listesi]
    B --> C[Siparişi aç]
    C --> D[Tabloyu oku<br/>komponent × adım]
    D --> E{Eksik PL?}
    E -- evet --> F[PL = yükleme − offset<br/>yaz ve kaydet]
    E -- hayır --> G{PL geçmiş,<br/>GE boş?}
    F --> G
    G -- evet --> H[Onaylandı + GE yaz<br/>kaydet ve doğrula]
    G -- hayır --> I[Listeye dön]
    H --> I
    I --> C
    I --> J[Excel raporu]
```

## Proje yapısı

| Dosya | Görevi |
| --- | --- |
| `main.py` | Akışı yönetir: siparişleri sırayla işler, çökme sonrası kaldığı yerden devam eder, Excel'i yazar. |
| `cps_bot.py` | Tarayıcıyla ilgili her şey: giriş, gezinme, tıklama, tarih yazma, kaydetme, doğrulama. |
| `cps_scraper.py` | Sadece okur ve karar verir: tablo okuma, tarih ayrıştırma, iş kuralları. |
| `config.py` | Sabitler, adım tanımları ve ayar yükleme. |
| `ayarlar.example.json` | Örnek ayar dosyası (gizli bilgi içermez). |
| `tests/` | İş kurallarının testleri; tarayıcı gerektirmez. |

## İş kuralları

**PL hesaplama.** Her adımın planlanan tarihi = CPS Yükleme Tarihi − adımın gün offset'i (ör. kumaş/iplik alımı yüklemeden 60 gün önce). Offset'ler `ayarlar.json` içinden değiştirilebilir; depodaki değerler örnektir. Yükleme tarihi tablodan okunamazsa **hiçbir PL yazılmaz**, çünkü tahmine dayalı yazım yanlış yıl gibi hatalara yol açıyordu.

**GE yazma.**

| Durum | Bot ne yapar |
| --- | --- |
| PL yok | Dokunmaz |
| GE zaten dolu | Dokunmaz |
| GE dolu ama PL'den 180 günden fazla uzak (şüpheli) | `strict`: dokunmaz · `aggressive`: PL geçmişteyse GE = PL yazar |
| PL bugün veya geçmişte, GE boş | GE = PL yazar |
| PL gelecekte | Yazmaz |

**Excel renkleri.** Yeşil: tamamlandı · Kırmızı: gecikmiş veya 3 gün içinde · Mavi: 4–5 gün içinde · Sarı: yeni siparişte PL girilmeli · Mor sipariş no: yeni sipariş · Turuncu satır: takip ekranı açılamadı, elle kontrol.

## Karşılaşılan sorunlar ve çözümleri

| Sorun | Çözüm |
| --- | --- |
| Portal bir GE alanının en fazla 2 kez değiştirilmesine izin veriyor. | Önce "Onaylandı" (portal bugünü yazar), sonra doğru tarih, sonra kaydet: tam 2 değişiklik. |
| "Onaylandı" seçilince portal PL'yi de değiştirebiliyor. | Onaydan sonra PL kontrol edilir, değiştiyse geri yazılır. |
| Hücre metnindeki ikinci tarih komşu hücreden sızabiliyor. | GE yalnızca kendi alanından okunur; metinden tahmin yapılmaz. |
| Angular bileşen id'leri (`mat-select-3` gibi) her açılışta değişiyor. | Adımlar hücrenin CSS sınıfındaki anahtar kelimeyle tanınır; id bazlı seçiciler önbelleğe alınmaz. |
| Elementler sık yer değiştiriyor. | `find_element_resilient`: her işlem için birden fazla seçici sırayla denenir, çalışan hatırlanır. |
| Siparişe tıklayınca liste satırları geçersiz (stale) oluyor. | Sipariş numaraları önce okunur, her sipariş numarasıyla yeniden bulunur. |
| Uzun çalışmada tarayıcı oturumu kopabiliyor. | Bot kendini yeniden başlatır ve işlenmiş siparişleri atlayarak devam eder. |
| Kaydet'e basmak kaydı garanti etmiyor. | Düzenleme modunun kapanması beklenir, hata bildirimi okunur, tablo yeniden taranır. |

## Kurulum ve çalıştırma

```bash
git clone <bu-depo>
cd cps-siparis-takip-otomasyonu
pip install -r requirements.txt

cp ayarlar.example.json ayarlar.json   # kendi değerlerinizi girin
```

Kullanıcı adı ve şifreyi dosyaya yazmak yerine ortam değişkeni olarak vermeniz önerilir:

```bash
# Windows (PowerShell)
$env:CPS_KULLANICI_ADI = "kullanici"
$env:CPS_SIFRE = "sifre"
$env:CPS_PORTAL_URL = "https://..."

python main.py
```

İlk denemelerde `max_orders` değerini küçük tutun, `test_otomasyon_siparis_no` ile tek bir siparişte deneyin ve `actualize_mode` değerini `strict` bırakın.

## Testler

```bash
pytest -q
```

Testler tarih ayrıştırma, PL hesabı, GE yazma kuralı ve sipariş sınıflandırmasını kapsar. Portal erişimi gerektirmez.

## Bilinen sınırlar

- Bot belirli bir portalın arayüzüne göre yazıldı; bazı XPath'ler sayfa yapısına bağlı ve arayüz değişirse güncellenmesi gerekir.
- Bazı beklemeler hâlâ sabit süreli (`time.sleep`); bunlar koşullu beklemelere çevrilebilir.
- Yeni siparişte PO indirme ve alt tedarikçi atama akışı deneyseldir ve varsayılan olarak kapalıdır.

## Teknolojiler

Python · Selenium · pandas · openpyxl · pytest
