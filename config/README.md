# JARVIS CORE — config/

**Amaç:** JARVIS'in yapılandırma ayarlarının tutulduğu dizin.
Secret, token veya API key değerleri burada saklanmaz.

---

## Genel Bakış

JARVIS'in davranışını özelleştiren ayarlar bu dizinde tutulur.
Tüm config dosyaları insan tarafından okunabilir Markdown veya JSON formatındadır.
Hassas bilgiler (secret, token, key) kesinlikle bu dizinde yer almaz.

---

## Yapılandırma Dosyaları (Planlanan)

```
config\
├── README.md              ← Bu dosya
├── jarvis_settings.md     ← Genel JARVIS davranış ayarları
├── agent_settings.md      ← Ajan bazlı özel ayarlar
├── project_defaults.md    ← Yeni projeler için varsayılan ayarlar
└── paths.md               ← Sistem yolları ve dizin tanımları
```

---

## jarvis_settings.md — Planlanan İçerik

```markdown
# JARVIS Genel Ayarlar

## Dil
default_language: tr  # Türkçe yanıt ver

## Onay Gerektiren İşlemler
require_confirmation_for:
  - file_delete
  - system_settings_change
  - bulk_file_operations
  - git_force_push
  - branch_delete

## Loglama
log_level: INFO           # INFO / WARN / ERROR / AUDIT
log_directory: <JARVIS klasörü>\logs\
auto_log_enabled: true

## Çalışma Alanı
workspace_directory: <JARVIS klasörü>\workspace\
temp_cleanup_on_session_end: true

## Güvenlik
read_env_files: false          # .env dosyalarını okuma
log_secret_values: false       # Secret değerleri loglama
max_file_read_lines: 2000      # Tek seferde okunacak max satır
```

---

## agent_settings.md — Planlanan İçerik

```markdown
# Ajan Ayarları

## CodingAgent
preferred_python: 3.11        # 3.11 mi 3.13 mü kullan?
auto_test_after_change: true  # Değişiklik sonrası test çalıştır
lint_on_save: false

## GitAgent
default_branch: main
auto_gitignore: true          # git init'de otomatik .gitignore oluştur
commit_message_language: tr   # Türkçe commit mesajı

## SystemAgent
allow_execution_policy_change: false   # Onay olmadan değiştirme
allow_path_change: false
allow_service_management: false

## LocalAIAgent
ollama_host: localhost
ollama_port: 11434
default_model: ""             # Boş = kullanıcıya sor
```

---

## paths.md — Planlanan İçerik

```markdown
# Sistem Yolları

## JARVIS Ana Dizinleri
jarvis_root:    <JARVIS klasörü>\
jarvis_core:    <JARVIS klasörü>\core\
jarvis_agents:  <JARVIS klasörü>\agents\
jarvis_memory:  <JARVIS klasörü>\memory\
jarvis_projects:<JARVIS klasörü>\projects\
jarvis_logs:    <JARVIS klasörü>\logs\
jarvis_config:  <JARVIS klasörü>\config\
jarvis_workspace:<JARVIS klasörü>\workspace\

## Kullanıcı Dizinleri
user_home:      %USERPROFILE%\
user_desktop:   %USERPROFILE%\Desktop\
user_documents: %USERPROFILE%\Documents\

## Proje Kökleri
projects_root:  %USERPROFILE%\Desktop\

## Araç Yolları
python_311:     C:\Program Files\Python311\python.exe
python_313:     %USERPROFILE%\AppData\Local\Programs\Python\Python313\python.exe
node:           C:\Program Files\nodejs\node.exe
git:            C:\Program Files\Git\cmd\git.exe
flutter:        C:\flutter\bin\flutter.bat
ollama:         %USERPROFILE%\AppData\Local\Programs\Ollama\ollama.exe
```

---

## Güvenlik Prensipleri

Bu dizinde **asla** bulunmayacak bilgi türleri:

| Yasak İçerik              | Nerede Tutulmalı             |
|---------------------------|------------------------------|
| API key değerleri         | Proje `.env` dosyası         |
| OAuth token               | Proje `.env` dosyası         |
| Şifreler                  | Windows Credential Manager   |
| SSH private key           | `%USERPROFILE%\.ssh\`       |
| Database connection string| Proje `.env` dosyası         |

---

## Versiyon Geçmişi

| Versiyon | Tarih      | Değişiklik                              |
|----------|------------|-----------------------------------------|
| 1.0      | 2026-09-21 | Config yapısı tanımlandı (uygulama yok) |