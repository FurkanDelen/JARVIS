# JARVIS CORE — commands/

**Amaç:** JARVIS'e verilebilecek komutların tanımı, formatı ve şablonları.

---

## Genel Bakış

Kullanıcı JARVIS'e doğal dilde komut verebilir.
Bu dizin, komut kategorilerini, sözdizim şablonlarını ve örnekleri tanımlar.

Komutlar iki türdedir:
- **Serbest form:** Doğal dilde verilen talimatlar (en yaygın kullanım)
- **Yapılandırılmış form:** Belirli şablona uyan hızlı komutlar (gelecekte)

---

## Komut Kategorileri

### 1. Keşif Komutları
Sistemi veya projeyi analiz et; hiçbir şeyi değiştirme.

```
Örnekler:
- "english-game projesini analiz et"
- "GoldBot'ta hangi Python kütüphaneleri kullanılıyor?"
- "Desktop'taki tüm Flutter projelerini listele"
- "JARVIS'in mevcut yeteneklerini raporla"
```

Risk Seviyesi: **LOW** — Onay gerekmez.

---

### 2. Dosya Oluşturma Komutları
Yeni dosya veya klasör oluştur.

```
Örnekler:
- "english-game için README.md oluştur"
- "GoldBot'a requirements.txt ekle"
- "projects\goldbot.md metadata dosyasını oluştur"
```

Risk Seviyesi: **MEDIUM** — Onay gerekmez, ama oluşturma öncesi bilgilendir.

---

### 3. Kod Yazma / Düzenleme Komutları
Mevcut dosyayı düzenle veya yeni kod yaz.

```
Örnekler:
- "GoldBot main.py dosyasına hata yakalama ekle"
- "LinguaForge'daki login sayfasını düzelt"
- "english-game index.html'e navbar ekle"
```

Risk Seviyesi: **HIGH** — Mevcut dosya üzerine yazmadan önce bilgilendir.

---

### 4. Git Komutları
Git işlemleri.

```
Örnekler:
- "english-game'i git repo'ya başlat"
- "GoldBot'u GitHub'a yükle"
- "hafiza_sarayi için .gitignore oluştur"
- "tüm projelerin git durumunu kontrol et"
```

Risk Seviyesi: **MEDIUM** — Push/force push için onay ister.

---

### 5. Sistem Komutları
Windows sistem işlemleri.

```
Örnekler:
- "Ollama çalışıyor mu kontrol et"
- "Python hangi sürümü kullanıyor?"
- "JARVIS için log oluştur"
```

Risk Seviyesi: **HIGH** — Ayar değiştirme için onay ister.

---

### 6. Araştırma Komutları
Bilgi arama ve açıklama.

```
Örnekler:
- "Flutter 3.x'te state management için en iyi yaklaşım nedir?"
- "MQL5'te trailing stop nasıl implement edilir?"
- "Python 3.11 ile 3.13 arasındaki farklar nelerdir?"
```

Risk Seviyesi: **LOW** — Onay gerekmez.

---

### 7. Hafıza Komutları
JARVIS'in bağlamını güncelle veya sorgula.

```
Örnekler:
- "GoldBot hakkında ne biliyorsun?"
- "Bu oturumda öğrendiklerini kaydet"
- "LinguaForge projesinin metadata'sını güncelle"
```

Risk Seviyesi: **LOW / MEDIUM**

---

### 8. Toplu Komutlar
Birden fazla adım içeren karmaşık görevler.

```
Örnekler:
- "tüm Desktop projelerini git'e başlat ve metadata oluştur"
- "english-game projesini production'a hazır hale getir"
- "GoldBot'u analiz et, eksikleri bul ve düzelt"
```

Risk Seviyesi: **HIGH** — Her adım öncesi bilgilendir; kritik adımlarda onay al.

---

## Komut Şablon Dosyaları (Gelecek)

```
commands\
├── README.md              ← Bu dosya
├── discovery.md           ← Keşif komut şablonları
├── coding.md              ← Kod yazma/düzenleme şablonları
├── git.md                 ← Git komut şablonları
├── system.md              ← Sistem komut şablonları
└── batch.md               ← Toplu işlem şablonları
```

---

## Komut Yürütme Garantileri

Her komut için JARVIS şunları garanti eder:

1. Komutu anladığını özetler
2. Yapacağı adımları listeler
3. Risk varsa belirtir
4. İşlem sonunda ne yapıldığını raporlar
5. Başarısız olursa nedenini açıklar

---

## Versiyon Geçmişi

| Versiyon | Tarih      | Değişiklik                         |
|----------|------------|------------------------------------|
| 1.0      | 2026-09-21 | Komut kategorileri tanımlandı      |