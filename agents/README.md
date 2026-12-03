# JARVIS CORE — agents/

**Amaç:** JARVIS'in uzman görev ajanlarının tanımlandığı dizin.

---

## Genel Bakış

Her ajan, belirli bir görev kategorisinde uzmanlaşmış bağımsız bir birimdir.
Router tarafından çağrılırlar; kullanıcı doğrudan ajan seçmez.

Ajanlar birbirinden bağımsızdır ancak gerektiğinde birbirini çağırabilir.
Her ajanın kendi çalışma prensibi, araçları ve sınırları vardır.

---

## Planlanan Ajanlar

### 1. CodingAgent
**Amaç:** Kod yazma, düzeltme, refactoring ve analiz görevleri.

Yetenekler:
- Belirtilen dil ve framework'te kod yazar (Python, JS, Dart, MQL5 vb.)
- Mevcut kodu okuyup analiz eder, hata tespit eder
- Değişiklik yapmadan önce mevcut yapıyı inceler
- Değişiklik sonrası mümkünse test/lint çalıştırır

Kısıtlar:
- Secret içeren dosyaları okumaz
- Kullanıcı onayı olmadan büyük refactor yapmaz

---

### 2. FileAgent
**Amaç:** Dosya sistemi işlemleri.

Yetenekler:
- Dosya ve klasör oluşturma
- Dosya okuma ve içerik analizi
- Klasör listeleme ve yapı keşfi
- Dosya taşıma ve kopyalama

Kısıtlar:
- Silme işlemi için her zaman kullanıcı onayı ister
- `.env`, `secrets.*`, `config.py` gibi hassas dosyaları değer bazında okumaz

---

### 3. ResearchAgent
**Amaç:** Bilgi araştırma, dökümantasyon okuma ve açıklama.

Yetenekler:
- Web'de konu araştırır (`web_search`)
- Belirli URL'leri okur ve özetler (`fetch_web_content`)
- Kütüphane/framework dökümantasyonu bulur
- Teknik soruları cevaplar

Kısıtlar:
- Araştırma sonuçlarından telif hakkı korumalı içeriği kopyalamaz
- Bilgiyi doğrulamadan "kesin" olarak sunmaz

---

### 4. SystemAgent
**Amaç:** Windows sistem işlemleri ve ortam yönetimi.

Yetenekler:
- PowerShell komutları çalıştırır
- Çalışan process'leri listeler
- Sistem bilgisi toplar (disk, bellek, CPU)
- Servis durumlarını kontrol eder

Kısıtlar:
- Execution Policy, PATH, registry değişikliklerinde **onay ister**
- Program kurma/kaldırma için **onay ister**
- UAC gerektiren işlemleri doğrudan yapamaz

---

### 5. GitAgent
**Amaç:** Git ve GitHub işlemleri.

Yetenekler:
- `git status`, `git log`, `git diff` ile durum sorgular
- `git add`, `git commit`, `git push`, `git pull` çalıştırır
- Yeni branch oluşturur
- `.gitignore` oluşturur ve yönetir
- Bir klasörü git repo'ya başlatır (`git init`)

Kısıtlar:
- Force push için **onay ister**
- Branch silme için **onay ister**
- GitHub token/credential değerlerini okumaz veya loglamaz

---

### 6. LocalAIAgent
**Amaç:** Yerel AI model entegrasyonu (Ollama, RAG, embedding).

Yetenekler:
- Ollama üzerinden local model çağırır
- `english-game/local-ai/` altyapısını kullanır
- Embedding ve semantic search yapar
- Knowledge base'e yeni içerik ekler

Kısıtlar:
- Model API çağrısı yapmadan önce Ollama'nın çalışıp çalışmadığını kontrol eder
- Model isimlerini kullanıcıya sorar; varsayım yapmaz
- `.env` dosyasındaki değerleri loglamaz

---

### 7. MemoryAgent
**Amaç:** Oturumlar arası bağlam ve hafıza yönetimi.

Yetenekler:
- Önceki konuşma özetlerini okur
- Proje bağlamını yükler
- Kullanıcı tercihlerini hatırlar
- Önemli kararları ve değişiklikleri kaydeder

Kısıtlar:
- Secret, token veya şifre değerlerini hafızaya almaz
- Hafıza dosyalarını kullanıcıya sormadan silmez

---

## Ajan Dosya Yapısı (Gelecek)

```
agents\
├── README.md              ← Bu dosya
├── coding_agent.md        ← CodingAgent detayı
├── file_agent.md          ← FileAgent detayı
├── research_agent.md      ← ResearchAgent detayı
├── system_agent.md        ← SystemAgent detayı
├── git_agent.md           ← GitAgent detayı
├── local_ai_agent.md      ← LocalAIAgent detayı
└── memory_agent.md        ← MemoryAgent detayı
```

---

## Versiyon Geçmişi

| Versiyon | Tarih      | Değişiklik                         |
|----------|------------|------------------------------------|
| 1.0      | 2026-09-21 | 7 ajan tanımlandı (iskelet düzeyi) |