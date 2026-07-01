# YouTube Comment Collection

Proyek awal untuk mengumpulkan komentar YouTube terkait wacana publik kasus pengadaan Chromebook Nadiem Makarim.

## 0. Install Python 3.12

Gunakan Python 3.12 untuk menjalankan project ini. Jangan gunakan Python 3.14 karena beberapa package seperti `pandas` bisa gagal install.

Download Python 3.12 dari:

```text
https://www.python.org/downloads/release/python-31210/
```

Saat install di Windows, centang:

```text
Add python.exe to PATH
```

Setelah install, tutup PowerShell lalu buka lagi. Cek versi Python:

```powershell
py -3.12 --version
```

Jika berhasil, buat virtual environment di folder project:

```powershell
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## 1. Siapkan API key

Gunakan **YouTube Data API v3** dari Google Cloud Console, lalu buat file `.env` berdasarkan `.env.example`.

```env
YOUTUBE_API_KEY=api_key_kamu
```

## 2. Install dependensi

Jika sudah memakai virtual environment dari langkah `0`, cukup jalankan:

```powershell
python -m pip install -r requirements.txt
```

Jika `pip` tidak dikenali, gunakan `python -m pip`, bukan `pip` langsung.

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
## 4.1 Jalankan collector YouTube dari link

Jika tidak ingin mencari lewat keyword, masukkan link video, Shorts, atau playlist ke:

```text
youtube_urls.txt
```

Lalu jalankan untuk mengambil semua komentar:

```powershell
python collect_youtube_comments_by_url.py --target-total-comments 200 --max-comments-per-video 300
```

Atau langsung kirim link dari command line:

```powershell
python collect_youtube_comments_by_url.py --video-url "https://www.youtube.com/watch?v=VIDEO_ID" --target-total-comments 100
```

Jika hanya ingin komentar yang mengandung emoji, tambahkan:

```powershell
python collect_youtube_comments_by_url.py --emoji-only --target-total-comments 200
```

Output default versi link:

```text
data/raw/youtube_videos_by_url.csv
data/raw/youtube_comments_by_url.csv
```

Secara default, CSV memakai pemisah titik koma `;` agar saat dibuka di Excel Indonesia hasilnya langsung masuk ke kolom terpisah.

Jika CSV YouTube terlanjur terbuka menjadi satu kolom, biasanya file lama dibuat dengan delimiter koma `,`. Hapus file output lama lalu jalankan ulang script setelah update ini:

```text
data/raw/youtube_videos.csv
data/raw/youtube_comments.csv
```

Jika ingin CSV standar dengan koma, jalankan:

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

## Ringkasan pengaturan semua medsos

Bagian yang paling sering diganti ada di file keyword/URL dan argumen jumlah data saat menjalankan script.

| Platform | Ganti keyword/URL di mana | Script | Pengaturan jumlah data |
| --- | --- | --- | --- |
| YouTube | `youtube_keywords.txt` | `collect_youtube_comments.py` | `--target-total-comments`, `--max-videos-per-keyword`, `--max-comments-per-video` |
| YouTube dari link | `youtube_urls.txt` atau `--video-url` | `collect_youtube_comments_by_url.py` | `--target-total-comments`, `--max-comments-per-video`, `--max-videos-per-playlist` |
| Threads | `threads_keywords.txt` | `collect_threads_selenium.py` | `--target-total-posts`, `--max-posts-per-keyword`, `--target-total-comments`, `--max-comments-per-post` |
| Instagram | `instagram_urls.txt`, `instagram_keywords.txt`, `instagram_profiles.txt`, atau `--post-url` | `collect_instagram_comments.py` | `--target-total-comments`, `--max-comments-per-post` |
| Facebook | `facebook_urls.txt`, `facebook_keywords.txt`, `facebook_pages.txt`, atau `--post-url` | `collect_facebook_comments.py` | `--target-total-comments`, `--max-comments-per-post` |
| X/Twitter | `twitter_urls.txt`, `twitter_keywords.txt`, atau `--post-url` | `collect_twitter_comments.py` | `--target-total-comments`, `--max-comments-per-post` |
| TikTok | `tiktok_keywords.txt` dan `tiktok_urls.txt` | `collect_tiktok_comments.py` | `--target-total-comments`, `--max-comments-per-video` |

Folder `data/` berisi output CSV dan profil Chrome untuk sesi login Selenium. Folder ini tidak ikut GitHub karena sudah masuk `.gitignore`.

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

## Instagram

Instagram dikumpulkan memakai Selenium dari daftar URL post/reel. Tidak ada username/password akun Instagram di kode.

Ganti target post/reel di `instagram_urls.txt`.
Formatnya satu target per baris:

```text
keyword;https://www.instagram.com/p/SHORTCODE/
keyword;https://www.instagram.com/reel/SHORTCODE/
```

Contoh:

```text
Nadiem Chromebook;https://www.instagram.com/p/XXXXXXXXXXX/
Chromebook Nadiem;https://www.instagram.com/reel/YYYYYYYYYYY/
```

Jalankan:

```powershell
python collect_instagram_comments.py --no-headless --target-total-comments 250 --max-comments-per-post 50
```

Bagian yang biasanya diganti:

- `instagram_urls.txt`: daftar URL post/reel Instagram.
- `instagram_keywords.txt`: keyword untuk pencarian otomatis Instagram jika URL manual belum cukup.
- `instagram_profiles.txt`: profil Instagram cadangan untuk dicari post/reel-nya jika search tidak menemukan URL.
- `--post-url`: alternatif jika ingin memasukkan URL langsung dari command.
- `--target-total-comments`: total komentar Instagram yang ingin dikumpulkan.
- `--max-comments-per-post`: maksimal komentar dari satu post/reel.
- `--login-wait`: waktu tunggu login manual, contoh `--login-wait 60`.

Contoh URL langsung tanpa mengedit file:

```powershell
python collect_instagram_comments.py --no-headless --post-url "https://www.instagram.com/p/SHORTCODE/" --target-total-comments 100 --max-comments-per-post 25
```

Output:

```text
data/raw/instagram_comments.csv
```

## Facebook

Facebook dikumpulkan memakai Selenium dari daftar URL post. Tidak ada akun Facebook di repo.

Ganti target post di `facebook_urls.txt`.
Formatnya satu target per baris:

```text
keyword;https://www.facebook.com/.../posts/...
```

Contoh:

```text
Nadiem Chromebook;https://www.facebook.com/example/posts/pfbid...
```

Jalankan:

```powershell
python collect_facebook_comments.py --no-headless --target-total-comments 250 --max-comments-per-post 60
```

Bagian yang biasanya diganti:

- `facebook_urls.txt`: daftar URL post Facebook.
- `facebook_keywords.txt`: keyword untuk pencarian otomatis Facebook jika URL manual belum cukup.
- `facebook_pages.txt`: halaman Facebook cadangan untuk dicari post-nya jika search tidak menemukan URL.
- `--post-url`: alternatif jika ingin memasukkan URL langsung dari command.
- `--target-total-comments`: total komentar Facebook yang ingin dikumpulkan.
- `--max-comments-per-post`: maksimal komentar dari satu post.
- `--login-wait`: waktu tunggu login manual, contoh `--login-wait 60`.
- `--comment-scroll-rounds`: jumlah scroll komentar jika komentar belum banyak terbuka.

Contoh:

```powershell
python collect_facebook_comments.py --no-headless --login-wait 60 --target-total-comments 300 --max-comments-per-post 75
```

Output:

```text
data/raw/facebook_comments.csv
```

## X/Twitter

X/Twitter dikumpulkan memakai Selenium dari daftar URL tweet/post. Tidak ada akun X/Twitter di repo.

Ganti target post di `twitter_urls.txt`.
Formatnya satu target per baris:

```text
keyword;https://x.com/username/status/1234567890
```

Contoh:

```text
Nadiem Chromebook;https://x.com/example/status/1234567890
```

Jalankan:

```powershell
python collect_twitter_comments.py --no-headless --target-total-comments 250 --max-comments-per-post 50
```

Bagian yang biasanya diganti:

- `twitter_urls.txt`: daftar URL post X/Twitter.
- `twitter_keywords.txt`: keyword untuk pencarian otomatis X/Twitter jika URL manual belum cukup.
- `--post-url`: alternatif jika ingin memasukkan URL langsung dari command.
- `--target-total-comments`: total reply/komentar yang ingin dikumpulkan.
- `--max-comments-per-post`: maksimal reply dari satu post.
- `--login-wait`: waktu tunggu login manual, contoh `--login-wait 60`.
- `--reply-scroll-rounds`: jumlah scroll reply jika reply belum banyak terbuka.

Contoh:

```powershell
python collect_twitter_comments.py --no-headless --login-wait 60 --target-total-comments 300 --max-comments-per-post 60
```

Output:

```text
data/raw/twitter_comments.csv
```

## TikTok

TikTok dikumpulkan memakai Selenium. Script mencari URL video TikTok dari Google Search, lalu mengambil komentar dari video yang ditemukan.

Ganti keyword TikTok di `tiktok_keywords.txt`.
Formatnya satu keyword per baris.

```text
Nadiem Chromebook
kasus Chromebook
korupsi Chromebook
```

Jika Google Search terkena CAPTCHA atau tidak menemukan video, script memakai daftar cadangan dari `tiktok_urls.txt`.
Formatnya:

```text
keyword;https://www.tiktok.com/@username/video/1234567890
```

Jalankan:

```powershell
python collect_tiktok_comments.py --no-headless --target-total-comments 250 --max-comments-per-video 50
```

Bagian yang biasanya diganti:

- `tiktok_keywords.txt`: keyword pencarian TikTok lewat Google.
- `tiktok_urls.txt`: daftar video cadangan/manual.
- `--target-total-comments`: total komentar TikTok yang ingin dikumpulkan.
- `--max-comments-per-video`: maksimal komentar dari satu video.

Output:

```text
data/raw/tiktok_comments.csv
```
