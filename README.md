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
Formatnya satu keyword per baris.

Contoh:

```text
Nadiem Chromebook
pengadaan Chromebook
korupsi Chromebook
```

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

Bagian yang biasanya diganti:

- `youtube_keywords.txt`: daftar keyword pencarian.
- `--target-total-comments`: total komentar yang ingin dikumpulkan.
- `--max-videos-per-keyword`: maksimal video yang dicek untuk tiap keyword.
- `--max-comments-per-video`: maksimal komentar yang diambil dari satu video.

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

Threads dikumpulkan memakai Selenium, tanpa API Threads, tanpa KeyAPI, dan tanpa token akun Threads di repo.

Ganti keyword pencarian di `threads_keywords.txt`.
Formatnya satu keyword per baris.

Contoh:

```text
Nadiem Chromebook
Chromebook Nadiem
pengadaan Chromebook
korupsi Chromebook
```

Setelah keyword siap, jalankan:

```powershell
python collect_threads_selenium.py --no-headless --target-total-posts 200 --max-posts-per-keyword 50 --target-total-comments 200 --max-comments-per-post 50
```

Bagian yang biasanya diganti:

- `threads_keywords.txt`: daftar keyword pencarian.
- `--target-total-posts`: total post Threads yang ingin dikumpulkan.
- `--max-posts-per-keyword`: maksimal post dari satu keyword.
- `--target-total-comments`: total komentar Threads yang ingin dikumpulkan.
- `--max-comments-per-post`: maksimal komentar dari satu post.

Contoh jika ingin mengambil 100 post dan 300 komentar:

```powershell
python collect_threads_selenium.py --no-headless --target-total-posts 100 --max-posts-per-keyword 25 --target-total-comments 300 --max-comments-per-post 30
```

Gunakan `--no-headless` jika ingin melihat browser dan login manual di Chrome jika Threads menampilkan halaman login/checkpoint. Data login, cookies, dan profil browser tetap tidak masuk GitHub karena folder `data/` diabaikan oleh `.gitignore`.

Jika hanya ingin mengumpulkan daftar post tanpa komentar:

```powershell
python collect_threads_selenium.py --skip-comments --target-total-posts 200 --max-posts-per-keyword 50
```

Output:

```text
data/raw/threads_posts.csv
data/raw/threads_comments.csv
```

Kolom utama `threads_posts.csv`:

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

Kolom utama `threads_comments.csv`:

- `platform`
- `keyword`
- `parent_post_id`
- `parent_post_url`
- `comment_id`
- `comment_url`
- `comment_text`
- `comment_author_username`
- `comment_author_name`
- `comment_published_at`
- `like_count`
- `reply_count`
- `repost_count`
- `quote_count`
- `collected_at`
