# JARVIS CORE — core/

**Amaç:** JARVIS'in merkezi bileşenlerini barındıran ana modül dizini.

---

## Bu Klasörün Rolü

`core/` dizini, JARVIS'in çalışmasını sağlayan temel yapı taşlarını içerir.
Ajan koordinasyonu, komut yönlendirme, oturum yönetimi ve sistem entegrasyonu
bu katmanda tanımlanır.

---

## Planlanan Bileşenler

### router
Kullanıcı komutlarını analiz eder ve uygun ajana yönlendirir.
Detay: `router.md`

### session
Aktif çalışma oturumunu yönetir.
Hangi proje üzerinde çalışıldığını, aktif bağlamı ve geçici durumu tutar.

### dispatcher
Ajan çağrılarını sıralar, önceliklendirir ve sonuçları toplar.

### validator
Kullanıcı komutunu çalıştırmadan önce güvenlik ve uygunluk kontrolü yapar.
Riskli işlemleri işaretler; onay gerektiren durumları belirler.

---

## Dosyalar

| Dosya       | Açıklama                                      |
|-------------|-----------------------------------------------|
| README.md   | Bu dosya — core modülü genel tanımı           |
| router.md   | Komut yönlendirme mimarisi ve kural seti      |

---

## Versiyon

| Versiyon | Tarih      | Değişiklik              |
|----------|------------|-------------------------|
| 1.0      | 2026-09-21 | İlk iskelet oluşturuldu |
