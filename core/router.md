# JARVIS CORE — Komut Yönlendirme Mimarisi (router.md)

**Versiyon:** 1.0
**Tarih:** 2026-09-21

---

## Genel Bakış

Router, kullanıcıdan gelen her komutu analiz eden ve en uygun ajana
yönlendiren JARVIS'in merkezi karar mekanizmasıdır.

Kullanıcı doğrudan ajan seçmez.
Kullanıcı sadece ne istediğini söyler; router hangi ajanın devreye gireceğine karar verir.

---

## Yönlendirme Akışı

```
Kullanıcı Komutu
       │
       ▼
  [1. PARSE]
  Komutu analiz et
  Niyet, konu, hedef dosya/proje tespit et
       │
       ▼
  [2. CLASSIFY]
  Komut kategorisini belirle:
  → Kodlama görevi?
  → Dosya işlemi?
  → Araştırma?
  → Sistem işlemi?
  → Git işlemi?
  → Hafıza/bağlam sorgusu?
  → Genel soru?
       │
       ▼
  [3. RISK CHECK]
  Riskli mi?
  → Dosya silme, sistem ayarı, toplu değişiklik?
  → Evet ise: kullanıcıya sor, onay al
  → Hayır ise: devam et
       │
       ▼
  [4. ROUTE]
  Uygun ajana yönlendir
       │
       ▼
  [5. EXECUTE]
  Ajan görevi çalıştırır
       │
       ▼
  [6. VALIDATE]
  Sonucu doğrula
       │
       ▼
  [7. LOG]
  İşlemi logla
       │
       ▼
  Kullanıcıya Rapor
```

---

## Komut Kategorileri ve Ajan Eşleştirmesi

| Komut Kategorisi          | Tetikleyici Anahtar Kelimeler                     | Yönlendirilen Ajan   |
|---------------------------|---------------------------------------------------|----------------------|
| Kodlama / Geliştirme      | yaz, düzelt, ekle, refactor, bug, hata, kod       | `CodingAgent`        |
| Dosya İşlemleri           | oluştur, sil, taşı, kopyala, listele, oku         | `FileAgent`          |
| Araştırma / Bilgi         | araştır, bul, açıkla, nedir, nasıl               | `ResearchAgent`      |
| Sistem İşlemleri          | çalıştır, başlat, durdur, kur, ayar, policy       | `SystemAgent`        |
| Git / GitHub              | commit, push, pull, branch, merge, repo           | `GitAgent`           |
| Hafıza / Bağlam           | hatırla, unutma, bağlam, önceki, proje neydi      | `MemoryAgent`        |
| Local AI                  | model, ollama, embedding, rag, local ai           | `LocalAIAgent`       |
| Genel Soru                | diğer tüm komutlar                                | `GeneralAgent`       |

---

## Öncelik Kuralları

1. Güvenlik kontrolü her zaman önce çalışır.
2. Birden fazla ajan eşleşirse, en spesifik olanı seçilir.
3. Belirsiz komutlar kullanıcıya geri döndürülür (açıklama istenir).
4. Zincirleme görevlerde (birden fazla ajan gerekiyorsa) sıra korunur.

---

## Risk Seviyesi Tanımları

| Seviye | Açıklama                                      | Aksiyon               |
|--------|-----------------------------------------------|-----------------------|
| LOW    | Okuma, listeleme, analiz                      | Direkt çalıştır       |
| MEDIUM | Yeni dosya oluşturma, küçük düzenleme         | Direkt çalıştır       |
| HIGH   | Mevcut dosya üzerine yazma, toplu değişiklik  | Kullanıcıya bildir    |
| CRITIC | Silme, sistem ayarı, secret erişimi           | Onay al, sonra çalıştır |

---

## Gelecek Geliştirmeler

- [ ] Doğal dil komut parser (NLP tabanlı intent detection)
- [ ] Bağlama duyarlı yönlendirme (önceki komutları hatırla)
- [ ] Çoklu ajan koordinasyonu (paralel görev yürütme)
- [ ] Komut şablonları ile hızlı yönlendirme

---

## Versiyon Geçmişi

| Versiyon | Tarih      | Değişiklik              |
|----------|------------|-------------------------|
| 1.0      | 2026-09-21 | İlk mimari tanımı       |
