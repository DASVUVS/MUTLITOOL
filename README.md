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
- Tlačítko **Update** je trvale v levém spodním menu a po spuštění samo hlídá novou verzi v GitHub Releases (`latest`).
- Stačí kliknout → `MultiTool.exe` samo stáhne novější `.exe`, pomocí dočasného skriptu přepíše původní soubor a automaticky se restartuje.

---

## 🚀 Jak aplikaci používat na Windows (bez Pythonu a bez Gitu)

1. Otevřete sekci **Releases** v tomto repozitáři a stáhněte si **`MultiTool.exe`** z vydání **MultiTool (Latest)**.
2. Dvakrát klikněte na **`MultiTool.exe`** — vše (včetně FFmpeg a všech knihoven) je už zabalené uvnitř.
3. Kdykoli přidáme novou funkci do větve `main`, GitHub Actions automaticky sestaví nový `MultiTool.exe` a vy v aplikaci jen kliknete na **🔄 Update**.

> **Poznámka k soukromému repozitáři:** Pokud je repozitář na GitHubu nastavený jako **Private**, pro automatickou kontrolu aktualizací bez přihlášení ho přepněte na **Public**, nebo jednou vložte svůj GitHub Token v záložce **Nastavení**.

### Pro vývojáře (spuštění ze zdrojového kódu)
Pokud chcete aplikaci spouštět nebo upravovat přímo z Pythonu, stačí spustit `start.bat` (automaticky vytvoří `.venv` a nainstaluje `requirements.txt`).