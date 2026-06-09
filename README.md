# YouTube Comment Collection

Proyek awal untuk mengumpulkan komentar YouTube terkait wacana publik kasus pengadaan Chromebook Nadiem Makarim.

## 1. Siapkan API key

Gunakan **YouTube Data API v3** dari Google Cloud Console, lalu buat file `.env` berdasarkan `.env.example`.

```env
YOUTUBE_API_KEY=api_key_kamu
```

## 2. Install dependensi

```powershell
pip install -r requirements.txt
```

## 3. Atur keyword

Edit `youtube_keywords.txt` jika ingin menambah atau mengurangi kata kunci.

## 4. Jalankan collector

Contoh pengambilan ringan:

```powershell
python collect_youtube_comments.py --max-videos-per-keyword 5 --max-comments-per-video 200
```

Contoh dengan rentang waktu:

```powershell
python collect_youtube_comments.py --published-after 2025-01-01T00:00:00Z --published-before 2026-01-01T00:00:00Z
```

Contoh mengambil total 200 komentar dari berbagai video:

```powershell
python collect_youtube_comments.py --target-total-comments 200 --max-videos-per-keyword 5 --max-comments-per-video 20
```

Pada contoh ini, script mencari beberapa video dari tiap keyword, tetapi hanya mengambil maksimal 20 komentar dari tiap video agar data lebih tersebar.

Output akan tersimpan di dua file:

```text
data/raw/youtube_videos.csv
data/raw/youtube_comments.csv
```

Secara default, CSV memakai pemisah titik koma `;` agar saat dibuka di Excel Indonesia hasilnya langsung masuk ke kolom terpisah. Jika ingin CSV standar dengan koma, jalankan:

```powershell
python collect_youtube_comments.py --csv-delimiter "," --max-videos-per-keyword 5 --max-comments-per-video 200
```

## Struktur data

`youtube_videos.csv` berisi metadata video. Satu baris berarti satu pasangan video dan keyword pencarian.

Kolom utama video:

- `platform`
- `keyword`
- `video_id`
- `video_url`
- `video_title`
- `channel_title`
- `video_published_at`
- `collected_at`

`youtube_comments.csv` berisi komentar. Satu baris berarti satu komentar.

Kolom utama komentar:

- `platform`
- `keyword`
- `video_id`
- `video_url`
- `video_title`
- `channel_title`
- `video_published_at`
- `comment_id`
- `comment_text`
- `comment_author`
- `comment_published_at`
- `like_count`
- `total_reply_count`
- `collected_at`

Relasi antar-file memakai kolom `video_id`.

## Catatan metodologis

Gunakan data untuk analisis agregat. Untuk publikasi akademik, sebaiknya anonimkan nama pengguna dan jangan menampilkan komentar lengkap yang sensitif tanpa kebutuhan analisis yang jelas.

## Threads

Threads bisa dikumpulkan lewat provider pihak ketiga agar tidak perlu verifikasi aplikasi Meta.

Default script `collect_threads_posts.py` memakai pola KeyAPI:

```text
https://api.keyapi.ai/v1/threads/search_recent
```

Tambahkan API key provider Threads ke `.env`:

```env
THREADS_PROVIDER_API_KEY=api_key_provider_threads
```

Jalankan total 200 post:

```powershell
python collect_threads_posts.py --provider keyapi --target-total-posts 200 --max-posts-per-keyword 50
```

Output:

```text
data/raw/threads_posts.csv
```

Kolom utama:

- `platform`
- `keyword`
- `post_id`
- `post_url`
- `post_text`
- `author_username`
- `author_name`
- `published_at`
- `like_count`
- `reply_count`
- `repost_count`
- `quote_count`
- `collected_at`

Jika provider kamu memakai endpoint berbeda, sesuaikan endpoint dan nama parameter:

```powershell
python collect_threads_posts.py --provider custom --api-endpoint "https://endpoint-provider-kamu" --query-param "query" --cursor-param "end_cursor"
```

Jika suatu saat memakai API resmi Meta, gunakan:

```powershell
python collect_threads_posts.py --provider meta --api-endpoint "https://graph.threads.net/keyword_search" --query-param "q" --cursor-param "after"
```

Jika request lokal terkena security checkpoint tetapi playground KeyAPI berhasil, salin response JSON playground ke file `.json` atau `.txt`, lalu import:

```powershell
python import_threads_keyapi_json.py "path\ke\response-keyapi.json" --keyword "Nadiem Chromebook"
```

Script import akan menambahkan data ke:

```text
data/raw/threads_posts.csv
```
