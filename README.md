# PLTS Monitoring Telegram Bot

Telegram Bot untuk memantau kondisi Pembangkit Listrik Tenaga Surya (PLTS) melalui Backend REST API v1.2.0. Bot ini dibuat menggunakan Python dengan library `python-telegram-bot` dan menyediakan informasi kondisi sistem, riwayat telemetri, serta notifikasi peringatan secara otomatis.

## Features

- `/start` - Mendaftarkan chat pengguna agar dapat menerima notifikasi peringatan.
- `/status` - Menampilkan data terkini dari 9 metrik kelistrikan yang mencakup Solar Panel, Load, dan Battery, beserta status sistem (`normal`, `warning`, atau `critical`).
- `/export` - Mengunduh riwayat data telemetri selama 7 hari terakhir dalam format CSV.
- `/help` - Menampilkan daftar perintah dan panduan penggunaan bot.
- `/stop` - Berhenti menerima notifikasi peringatan.
- **Automated Alerts** - Setiap 30 detik mengambil alert yang belum terkirim dari backend (`/api/v1/internal/alerts/undelivered`), mengirimnya ke semua chat yang terdaftar, lalu mencatat hasilnya. Daftar chat dan catatan pengiriman disimpan di backend, jadi tidak hilang saat bot restart.

### Environment

| Variabel | Keterangan |
|---|---|
| `Telegram_Bot_Token` | Token dari @BotFather |
| `BACKEND_API_URL` | Contoh `http://backend:3000/api/v1` |
| `SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD` | Akun untuk `/status` dan `/export` |
| `SERVICE_API_KEY` | Sama dengan `SERVICE_API_KEY` di backend, untuk endpoint internal |

## Getting Started

### Requirements

- Python 3.10+
- Telegram Bot Token
- Access to the PLTS Monitoring Backend API

### Installation

1. Clone repository:

   ```bash
   git clone <repository-url>
   cd <project-directory>

2. Install dependencies:
    ```bash
    pip install -r requirements.txt