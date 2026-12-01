# PLTS Monitoring Telegram Bot

Telegram Bot untuk memantau kondisi Pembangkit Listrik Tenaga Surya (PLTS) melalui Backend REST API v1.2.0. Bot ini dibuat menggunakan Python dengan library `python-telegram-bot` dan menyediakan informasi kondisi sistem, riwayat telemetri, serta notifikasi peringatan secara otomatis.

## Features

- `/start` - Mendaftarkan chat pengguna agar dapat menerima notifikasi peringatan.
- `/status` - Menampilkan data terkini dari 9 metrik kelistrikan yang mencakup Solar Panel, Load, dan Battery, beserta status sistem (`normal`, `warning`, atau `critical`).
- `/export` - Mengunduh riwayat data telemetri selama 7 hari terakhir dalam format CSV.
- `/help` - Menampilkan daftar perintah dan panduan penggunaan bot.
- **Automated Alerts** - Memeriksa peringatan baru dari Backend API setiap 30 detik dan mengirimkannya ke Telegram.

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