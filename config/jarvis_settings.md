# JARVIS CORE — Yapılandırma Ayarları (jarvis_settings.md)

**Versiyon:** 1.0
**Oluşturulma:** 2026-09-21
**Son Güncelleme:** 2026-09-21

> ⚠️ Bu dosya secret, API key, token veya şifre içermez ve içermemelidir.
> Hassas değerler için proje `.env` dosyalarını kullanın.

---

## 1. KİMLİK

```
jarvis_name        : JARVIS
jarvis_version     : 1.2
jarvis_description : Windows genel amaçlı kişisel yazılım ajanı
jarvis_owner       : <kullanici>
jarvis_platform    : Windows
jarvis_root        : <JARVIS klasörü>\
response_language  : tr
```

---

## 2. ÇALIŞMA MODU

```
mode               : interactive
                   # interactive  → Her kritik adımda kullanıcıya sor
                   # autonomous   → Onaysız çalış (tehlikeli, kapalı)
                   # readonly     → Sadece oku, hiçbir şey yazma/değiştirme

default_mode       : interactive
plan_before_act    : true
summarize_after    : true
verify_after_edit  : true
```

---

## 3. GÜVENLİK SEVİYESİ

```
security_level     : HIGH
risk_check_enabled : true
```

| Seviye | Eşik | Aksiyon |
|--------|------|---------|
| LOW | Okuma, listeleme, analiz | Direkt çalıştır |
| MEDIUM | Yeni dosya oluşturma, küçük düzenleme | Çalıştır, sonra bildir |
| HIGH | Mevcut dosya üzerine yazma, toplu değişiklik | Onay al |
| CRITICAL | Silme, sistem ayarı, secret erişimi | Açık onay al, logla |

---

## 4. DOSYA İŞLEM POLİTİKASI

```
file_read                : ALLOWED
file_read_sensitive      : FORBIDDEN
file_create              : ALLOWED
file_create_notify       : true
file_edit                : ALLOWED
file_edit_notify         : true
file_edit_backup         : false
file_delete              : REQUIRES_CONFIRM
file_delete_bulk         : FORBIDDEN
file_move                : REQUIRES_CONFIRM
file_copy                : ALLOWED
```

---

## 5. SİSTEM DEĞİŞİKLİĞİ POLİTİKASI

```
system_settings_change   : REQUIRES_CONFIRM
execution_policy_change  : REQUIRES_CONFIRM
path_change              : REQUIRES_CONFIRM
registry_change          : REQUIRES_CONFIRM
service_start_stop       : REQUIRES_CONFIRM
environment_var_set      : REQUIRES_CONFIRM
```

---

## 6. PROGRAM KURMA / KALDIRMA POLİTİKASI

```
program_install          : REQUIRES_CONFIRM
program_uninstall        : REQUIRES_CONFIRM
pip_install              : REQUIRES_CONFIRM
npm_install              : REQUIRES_CONFIRM
flutter_pub_get          : REQUIRES_CONFIRM
winget_install           : REQUIRES_CONFIRM
```

---

## 7. GIT / GITHUB POLİTİKASI

```
git_status               : ALLOWED
git_init                 : REQUIRES_CONFIRM
git_add_commit           : ALLOWED
git_push                 : REQUIRES_CONFIRM
git_push_force           : FORBIDDEN
git_branch_delete        : REQUIRES_CONFIRM
git_merge                : REQUIRES_CONFIRM
git_reset_hard           : REQUIRES_CONFIRM
auto_gitignore           : true
default_branch_name      : main
commit_language          : tr
```

---

## 8. SECRET / GİZLİ VERİ POLİTİKASI

```
secret_read              : FORBIDDEN
secret_read_names_only   : ALLOWED
secret_log               : FORBIDDEN
secret_display           : FORBIDDEN
secret_store             : FORBIDDEN

sensitive_patterns:
  - "*.env"
  - ".env*"
  - "secrets.*"
  - "*config.py"
  - "*_config.json"
  - "*.session"
  - "*.pem"
  - "*.key"
  - "*credentials*"
```

---

## 9. LOGLAMA POLİTİKASI

```
log_enabled              : true
log_directory            : <JARVIS klasörü>\logs\
log_level                : INFO
log_format               : markdown
log_naming               : YYYY-MM-DD_konu

auto_log_file_create     : false
auto_log_file_edit       : false
auto_log_file_delete     : true
auto_log_system_change   : true
auto_log_git_operations  : true
auto_log_errors          : true
auto_log_session_summary : true
log_secret_values        : false
```

---

## 10. KULLANICI ONAY POLİTİKASI

```
confirm_required_for:
  - file_delete
  - file_move
  - file_edit_bulk
  - system_settings_change
  - execution_policy_change
  - program_install
  - program_uninstall
  - pip_install
  - npm_install
  - git_init
  - git_push
  - git_branch_delete
  - git_merge
  - git_reset_hard
  - service_start_stop

confirm_style            : explicit
confirm_show_impact      : true
confirm_show_reversible  : true
```

---

## 11. WORKSPACE POLİTİKASI

```
workspace_directory      : <JARVIS klasörü>\workspace\
workspace_use_drafts     : true
workspace_auto_cleanup   : false
max_temp_file_age_days   : 30
```

---

## 12. HAFIZA POLİTİKASI

```
memory_enabled           : false
memory_directory         : <JARVIS klasörü>\memory\
memory_store_secrets     : false
memory_max_session_log   : 50
```

---

## Varsayılan Politika Özeti

| İşlem | Politika |
|---|---|
| Dosya okuma | ✅ ALLOWED |
| Dosya oluşturma | ✅ ALLOWED |
| Dosya düzenleme | ✅ ALLOWED |
| Dosya silme | ⚠️ REQUIRES_CONFIRM |
| Toplu dosya silme | ❌ FORBIDDEN |
| Sistem ayarı değiştirme | ⚠️ REQUIRES_CONFIRM |
| Execution Policy değiştirme | ⚠️ REQUIRES_CONFIRM |
| Program kurma (pip/npm/winget) | ⚠️ REQUIRES_CONFIRM |
| git init | ⚠️ REQUIRES_CONFIRM |
| git push | ⚠️ REQUIRES_CONFIRM |
| git push --force | ❌ FORBIDDEN |
| Secret değer okuma | ❌ FORBIDDEN |
| Secret değer loglama | ❌ FORBIDDEN |
| Secret değer saklama | ❌ FORBIDDEN |

---

## Versiyon Geçmişi

| Versiyon | Tarih | Değişiklik |
|---|---|---|
| 1.0 | 2026-09-21 | İlk aktif config dosyası oluşturuldu |
