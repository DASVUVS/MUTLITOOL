# 🛠️ MultiTool

Desktopová aplikace pro Windows (Python + PySide6) spojující **Multikonvertor**, **Stahování videí a audia ze sociálních sítí**, **GIF Studio** a **aktualizaci na jedno kliknutí**.

## ✨ Funkce

### 1. 🔄 Multikonvertor
Inteligentně rozpozná typ vloženého souboru (podporuje i drag & drop více souborů najednou) a nabídne jen smysluplné podporované cílové formáty:
- **Obrázky** (`PNG, JPG, WEBP, BMP, ICO, TIFF, GIF`) → `PNG, JPG, WEBP, BMP, ICO, TIFF, GIF, PDF` *(+ GIF → MP4/WEBM/MOV/MKV)*
- **Videa** (`MP4, MKV, WEBM, MOV, AVI, FLV, WMV, M4V…`) → `MP4, MKV, WEBM, MOV, AVI, GIF` nebo extrakce audia do `MP3, WAV, FLAC, M4A, OGG, AAC, OPUS`
- **Audio** (`MP3, WAV, FLAC, OGG, M4A, AAC, OPUS, WMA…`) → `MP3, WAV, FLAC, M4A, OGG, AAC, OPUS`
- **PDF** → `PNG, JPG, WEBP` (vysoké DPI bez nutnosti instalovat Poppler), `TXT` (extrakce textu), `DOCX` (Word)

### 2. ⬇️ Stahování videí a audia (YouTube / Twitter (X) / Instagram / TikTok)
- Stažení videa v různých formátech (`MP4, MKV, WEBM, MOV, AVI`) a kvalitách (`Nejlepší, 4K, 2K, 1080p, 720p, 480p, 360p`)
- Stažení pouze audia (`MP3, M4A, WAV, FLAC, OGG, OPUS`) s výběrem bitrate (`320–128 kbps`) nebo videa bez zvuku
- Živý náhled (název, náhledový obrázek, autor, délka, dostupná rozlišení)
- Volitelné načtení cookies z prohlížeče (Chrome/Edge/Firefox/Brave/Opera) v Nastavení pro soukromý nebo věkově omezený obsah

### 3. 🎞️ GIF Studio
- **Z lokálního videa** → kvalitní GIF pomocí 2-fázové palety FFmpeg (`palettegen` + `paletteuse`)
- **Z odkazu (Twitter/X, Instagram, TikTok, YouTube nebo přímý `.gif`)** → rozpozná Twitter/IG GIFy i videa a dá na výběr stáhnout jako **GIF** (s vlastním nastavením), **Video (`MP4, WEBM, MOV, MKV`)**, nebo **Audio (`MP3`)**
- Kompletní menu nastavení GIFu: ořez času (Od–Do), FPS (5–30), šířka, kvalita barev (256 / 128 / 64 barev), rychlost přehrávání (0.5×–2×), smyčka, **Reverse** a **Boomerang** efekt

### 4. 🔄 Tlačítko Update (aktualizace na 1 kliknutí)
- Tlačítko **Update** je trvale v levém spodním menu a automaticky hlídá nové verze.
- Stačí kliknout → aplikace stáhne nejnovější změny z GitHubu, nainstaluje případné nové knihovny, aktualizuje `yt-dlp` a sama se restartuje.

---

## 🚀 Jak aplikaci spustit na Windows (doporučeno pro 1-klik Update)

1. Nainstalujte [Python 3.10+](https://www.python.org/downloads/) *(při instalaci zaškrtněte **Add Python to PATH**)* a [Git](https://git-scm.com/download/win).
2. Naklonujte repozitář:
   ```cmd
   git clone https://github.com/DASVUVS/MUTLITOOL.git
   cd MUTLITOOL
   ```
3. Dvakrát klikněte na **`start.bat`**.
   - Při prvním spuštění si aplikace automaticky vytvoří `.venv` a nainstaluje všechny potřebné balíčky (včetně vestavěného FFmpeg — nic dalšího nemusíte řešit!).
   - Od příštího spuštění se aplikace otevře okamžitě.
   - Kdykoli přidáme novou funkci, stačí v aplikaci kliknout na tlačítko **🔄 Update**.

### Alternativa: Samostatný `.exe` soubor
Repozitář obsahuje i GitHub Actions workflow (`.github/workflows/build-windows.yml`), které umí sestavit samostatný `MultiTool.exe` (spustitelné ručně v záložce **Actions** nebo automaticky při vytvoření tagu `v*`).