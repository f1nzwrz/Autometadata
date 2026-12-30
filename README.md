# Auto Metadata Generator (Offline) — Professional Edition

Aplikasi desktop untuk generate metadata (Title, Description, Keywords,
Category, Author, Copyright) pada gambar secara otomatis menggunakan AI
vision model **lokal** (BLIP dari Salesforce, jalan di komputer sendiri,
tanpa perlu internet setelah model diunduh sekali di awal), dengan alur
**review-sebelum-tulis** dan **backup otomatis**, lalu menuliskannya ke file
gambar menggunakan ExifTool — sehingga pixel/kualitas gambar **tidak
berubah sama sekali** (hanya metadata di dalam file yang ditambahkan,
ukuran file naik sedikit karena data metadata itu sendiri, bukan karena
kompresi ulang).

## 1. Install Python

Download & install Python 3.9 atau lebih baru dari https://python.org
(saat install, centang "Add Python to PATH").

## 2. Install ExifTool

ExifTool adalah tool standar industri untuk membaca/menulis metadata gambar
secara lossless.

- **Windows**: download dari https://exiftool.org, ekstrak, lalu rename
  `exiftool(-k).exe` menjadi `exiftool.exe` dan taruh di folder yang ada di
  PATH (atau taruh sefolder dengan `app.py` — aplikasi ini otomatis mencari
  di folder sendiri juga).
- **Mac**: `brew install exiftool`
- **Linux**: `sudo apt install libimage-exiftool-perl`

Cek instalasi berhasil dengan menjalankan `exiftool -ver` di terminal/cmd.

## 3. Install dependency Python

Buka terminal/cmd di folder project ini, lalu jalankan:

```
pip install -r requirements.txt
```

Catatan: `torch` dan `transformers` cukup besar (beberapa ratus MB).
Jika komputer punya GPU NVIDIA, proses captioning akan lebih cepat
(otomatis terdeteksi), tapi CPU saja tetap bisa jalan (lebih lambat).

## 4. Jalankan aplikasi

```
python app.py
```

## Alur kerja (2 langkah, bukan langsung tulis)

Berbeda dari versi awal, sekarang ada langkah **review** di tengah supaya
tidak ada metadata yang tertulis "buta" ke file tanpa sempat dicek:

1. Klik **"Pilih Gambar..."** atau **"Pilih Folder..."** — file muncul di
   tabel dengan status "Menunggu".
2. Klik **"1) Analisis (AI)"** — AI membaca tiap gambar dan mengisi
   Title/Description/Keywords/Category di tabel. Ini belum menulis apa pun
   ke file, murni hasil analisis untuk direview.
3. **(Opsional tapi disarankan)** double-click baris mana pun di tabel untuk
   membuka jendela edit — cek dan perbaiki Title, Description, Keywords,
   atau Category sebelum ditulis ke file.
4. Klik **"2) Tulis ke File"** — akan muncul konfirmasi (berapa file, status
   backup) sebelum benar-benar menulis. Metadata ditulis ke file yang
   berstatus "Teranalisis" atau "Diedit".

Status per file yang mungkin muncul di tabel:
| Status | Artinya |
|---|---|
| Menunggu | Belum dianalisis |
| Teranalisis | Sudah dianalisis AI, siap ditulis |
| Diedit (siap ditulis) | Sudah dikoreksi manual, siap ditulis |
| Dilewati (sudah ada metadata) | Sudah punya Title sebelumnya, tidak disentuh (lihat Pengaturan) |
| Selesai ditulis | Metadata sudah tertulis ke file |
| Gagal analisis / Gagal tulis | Ada error — lihat panel Log untuk detail |

## Pengaturan (tombol "Pengaturan...")

- **Author / Creator, Copyright, Credit line** — diisi kalau kamu mau
  metadata itu ikut tertulis ke tiap file (field profesional yang biasa
  diminta stock site/klien). Kosongkan kalau tidak perlu.
- **Keyword yang selalu ditambahkan** — misal nama brand/toko, biar otomatis
  ikut di setiap file tanpa perlu ketik ulang.
- **Backup file asli sebelum menulis** (default: aktif) — menyalin file
  asli ke subfolder `_metadata_backup/` di folder yang sama sebelum
  metadata ditimpa. **Sangat disarankan tetap aktif** kecuali kamu yakin
  betul dengan hasil AI-nya.
- **Lewati file yang sudah punya Title/metadata** (default: aktif) —
  mencegah metadata yang sudah dikurasi manual sebelumnya tertimpa tanpa
  sengaja oleh hasil AI.
- **Simpan laporan CSV setelah selesai** (default: nonaktif, opsional) —
  hanya laporan/log untuk arsip pribadi kamu (nama file, title, keyword,
  status). **Ini bukan input** — alur kerja utama tetap tidak butuh CSV
  sama sekali, ini murni output tambahan kalau kamu mau.

Semua pengaturan ini tersimpan di `config.json` (dibuat otomatis di folder
yang sama dengan `app.py`) dan akan tetap ada saat aplikasi dibuka lagi.

## Keamanan & pencegahan kesalahan

- **Backup otomatis** sebelum file ditimpa (lihat Pengaturan) — kalau hasil
  AI ternyata kurang cocok, file asli masih ada di `_metadata_backup/`.
- **Konfirmasi sebelum menulis** — klik "Tulis ke File" akan menampilkan
  dialog konfirmasi berisi jumlah file dan status backup, bukan langsung
  jalan.
- **Validasi batas Adobe Stock** — Title dipotong otomatis kalau lebih dari
  200 karakter, Keywords dipotong kalau lebih dari 50 kata (batas keras
  Adobe Stock); setiap pemotongan dicatat di Log.
- **Tidak menimpa metadata lama secara diam-diam** — file yang sudah punya
  Title akan dilewati (bisa dimatikan di Pengaturan kalau memang mau
  menimpa ulang semuanya).

## Mengikuti panduan Adobe Stock

Logic Title & Keywords disesuaikan mengikuti beberapa aturan dari
*"Guide to Mastering Metadata for Adobe Stock"*:

- **Title**: ringkas (dipotong otomatis ke ±70 karakter saat generate, dan
  hard cap 200 karakter saat validasi akhir).
- **Keywords**: ditarget 15–35 kata dari beberapa variasi caption AI
  (bukan cuma 1 kalimat), hard cap 50 kata.
- **Kata benda tunggal**: `cats` → `cat`, `windows` → `window` (heuristik
  sederhana, bukan lemmatizer sempurna — sesekali bisa meleset untuk kata
  tidak umum, silakan koreksi manual lewat dialog edit kalau perlu).
- **Adjektif subjektif dibuang**: kata seperti "cute", "beautiful", "sensual"
  otomatis difilter dari keyword.
- **Urutan keyword**: kata-kata dari Title selalu ditaruh di 10 keyword
  pertama (paling berpengaruh ke hasil pencarian menurut panduan).
- **No people / nobody**: otomatis ditambahkan ke keyword kalau AI tidak
  mendeteksi kata terkait orang di caption.
- **Category**: tebakan kategori (Business, Food and drink, Landscapes,
  Sports, Graphic Resources, dll) berdasarkan kata kunci yang muncul,
  ditulis ke field IPTC "Supplemental Categories" — **ini heuristik
  ringan berbasis kata kunci, bisa saja meleset**, karena itu dibuat bisa
  diedit manual di dialog edit sebelum ditulis.

**Penting soal Category**: field ini adalah tag tambahan di file metadata,
**bukan** kategori resmi Adobe Stock. Kategori resmi Adobe Stock hanya bisa
dipilih lewat dropdown di website Contributor Adobe Stock saat kamu
benar-benar upload — tidak ada cara mengisinya lewat metadata file. Jangan
mengandalkan field ini sebagai pengganti langkah itu.

**Yang TIDAK diikuti** (karena butuh info yang tidak bisa diverifikasi AI
lokal dari gambar saja): field sensitif seperti etnisitas, usia spesifik,
orientasi, disabilitas — Adobe mensyaratkan ini hanya diisi kalau
*terverifikasi lewat model release*, jadi sengaja tidak di-generate
otomatis. Kalau perlu, tambahkan manual lewat dialog edit atau exiftool.

## Yang perlu diketahui

- **Tanpa CSV di alur utama**: metadata langsung ditulis ke dalam file
  gambar itu sendiri (format IPTC/XMP/EXIF standar). CSV di atas hanya
  laporan opsional, tidak pernah menjadi input.
- **Format didukung**: JPG, PNG, TIFF, WEBP.
- **Vector (SVG/AI/EPS)**: ExifTool bisa menulis XMP metadata ke SVG juga,
  tapi BLIP (model captioning) bekerja optimal untuk gambar raster/foto,
  bukan ilustrasi vector abstrak — hasil caption untuk vector art kompleks
  bisa kurang akurat.
- Aplikasi ini memakai model **BLIP-large** (±1.9GB, diunduh sekali di awal)
  untuk hasil caption yang lebih akurat. Konsekuensinya: proses generate
  lebih lambat dibanding model base, terutama di CPU (tanpa GPU NVIDIA).
  Untuk banyak gambar sekaligus, pertimbangkan menjalankan semalaman atau
  di komputer dengan GPU.
- Model AI tetap punya batas kemampuan untuk gambar yang sangat abstrak/
  stylized. Fitur review & edit di langkah 3 ada justru untuk menangkap dan
  mengoreksi kasus seperti ini sebelum tertulis permanen ke file.
