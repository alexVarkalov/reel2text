# reel2text

Instagram Reel → Markdown: подпись автора (Caption), речь (Transcript, Whisper + VAD) и надписи на видео (On-screen text, Claude vision). Один `<shortcode>.md` на рилс.

Есть CLI для пачки ссылок и веб-интерфейс. В веб-интерфейсе Claude дополнительно делает конспект с оценкой полезности, после чего результат можно сохранить заметкой в Obsidian, превратить в задачи Todoist или просто скопировать. Веб-интерфейс можно поднять на домашнем компе с видеокартой и пользоваться им с телефона вдвоём.

Пример результата:
```markdown
# @author — CyiEi2VM0Ov

- url: https://www.instagram.com/p/CyiEi2VM0Ov/
- date: 2023-10-18 · duration: 65 s · language: en
- transcribed with: mlx / mlx-community/whisper-large-v3-turbo
- on-screen text: claude-haiku-5-5

## Caption
…
## Transcript
…
_Corrected by Claude:_ “Clod” → “Claude”
## On-screen text
- 10 QUESTIONS TO ASK YOUR MANAGER
- …
```

## Установка

Нужны [uv](https://docs.astral.sh/uv/) и ffmpeg.

**Mac (Apple Silicon)**: транскрипция через mlx-whisper.
```bash
brew install ffmpeg uv
cd reel2text && uv sync --extra mac
```

**Linux + NVIDIA**: транскрипция через faster-whisper на CUDA.
```bash
sudo apt install ffmpeg
cd reel2text && uv sync --extra cuda
# если CUDA 12 / cuDNN 9 не стоят системно, подхватите библиотеки из venv:
export LD_LIBRARY_PATH=$(uv run python -c 'import os,nvidia.cublas.lib as a,nvidia.cudnn.lib as b;print(os.path.dirname(a.__file__)+":"+os.path.dirname(b.__file__))')
```
Без GPU тоже работает: `uv sync`, faster-whisper на CPU с моделью `small`.

**Windows + NVIDIA**: см. раздел «Домашний сервер» ниже.

**Доступ к Claude** (для текста с экрана): `brew install anthropics/tap/ant && ant auth login` на Mac или `export ANTHROPIC_API_KEY=...` на сервере. Без доступа используйте `--ocr local` (EasyOCR, ставится через `--extra local-ocr`, заметно хуже на кириллице) или `--ocr none`.

Модели скачиваются при первом запуске: Whisper с Hugging Face, EasyOCR в `~/.EasyOCR`.

## Веб-интерфейс

```bash
uv run reel2text serve          # откроет http://127.0.0.1:8765
```
Вставляете ссылку, выбираете уровень цены (оценка считается для конкретного рилса), смотрите ход обработки, затем текст и анализ: краткое содержание, оценку 1–5 и подходящие хабы. Дальше по кнопкам можно:
- **Obsidian:** сохранить заметку в формате шаблона Video кнопкой «Сохранить в Inbox» или «Сохранить в Z-Core» (список папок задаётся в `folders` в конфиге). Заголовок, текст и хабы правятся перед сохранением, исходные тексты добавляются свёрнутыми блоками, существующие заметки не перезаписываются.
- **Todoist:** создать задачи. Claude предлагает текст и проект или раздел из ваших существующих, всё можно поправить. Ссылка на рилс и метка `reel2text` добавляются сами.

Настройки лежат в `~/.config/reel2text/config.toml` и создаются при первом запуске: путь к хранилищу, папки для заметок, токен Todoist (Настройки → Интеграции → Разработчик, либо переменная `TODOIST_API_TOKEN`). Изменения подхватываются без перезапуска. Обработанные рилсы (`.md` + `.json`) хранятся в `~/.local/share/reel2text/reels`. Без пользователей в конфиге сервер работает без входа и слушает только `127.0.0.1`.

Под результатом всегда есть кнопки **«Скопировать конспект»** (заголовок, суть, пункты, оценка, предложенные задачи, ссылка), **«Скопировать всё»** (плюс транскрипт, текст с экрана и подпись) и **«Скачать .md»**. Это формат для тех, у кого нет Obsidian и Todoist.

## Домашний сервер (Windows, доступ по Wi-Fi)

Сайт крутится на компе с NVIDIA, а открывается с любого телефона или ноутбука в той же сети. Вход по имени и паролю. У каждого пользователя свои Obsidian, Todoist, анализ и история. Распознанный текст общий: рилс, который уже обработал один, второй откроет бесплатно.

1. В PowerShell: `winget install astral-sh.uv Gyan.FFmpeg`, затем переоткройте окно.
2. Скопируйте папку `reel2text` на комп и выполните в ней:
   ```powershell
   uv sync --extra cuda             # библиотеки CUDA ставятся в venv, отдельно CUDA ставить не нужно
   uv run reel2text adduser alex    # спросит пароль; повторите для второго пользователя
   ```
   Команда `adduser` для существующего имени меняет пароль, и все его сессии закрываются.
3. Доступ к Claude: `setx ANTHROPIC_API_KEY "sk-ant-..."` (ключ из console.anthropic.com), затем переоткройте окно.
4. В `%USERPROFILE%\.config\reel2text\config.toml` допишите интеграции нужным пользователям. Пути пишите в одинарных кавычках:
   ```toml
   [users.alex.obsidian]
   vault = 'C:\Users\alex\Documents\my_obsidian'
   folders = ["Inbox", "Z-Core"]
   [users.alex.todoist]
   token = "..."
   ```
   Пользователь без этих разделов получает только «Скопировать» и «Скачать .md».
5. Запустите `uv run reel2text serve --lan`. Сервер напечатает адрес для других устройств, вида `http://192.168.1.50:8765`. Когда Windows спросит про брандмауэр, разрешите доступ в **частных** сетях. Wi-Fi в Windows должен быть помечен как частная сеть.

**Obsidian.** Хранилище на компе синхронизирует Obsidian Sync. Синхронизация идёт только пока Obsidian открыт, поэтому держите его запущенным, например в автозагрузке.

**Автозапуск.** Положите в папку `shell:startup` (Win+R) файл `reel2text.bat`:
```bat
@echo off
cd /d C:\путь\к\reel2text
uv run reel2text serve --lan --no-browser
```
Чтобы адрес не менялся, закрепите IP компа в настройках роутера (DHCP-резервация).

Сайт работает по http, без https. В домашней сети это допустимо, но в публичную или гостевую сеть его не открывайте. Если для рилсов понадобятся cookies, на Windows берите `--cookies-from-browser firefox`: cookies Chrome под Windows не читаются.

## Цена

Перед запуском утилита покажет уровни с оценкой стоимости на весь батч (без уже обработанных рилсов) и спросит, какой взять. Без вопроса: `--tier <уровень>`. Если запуск не из терминала, берётся `standard`.

| `--tier` | Что делает | ~$ за рилс |
|---|---|---|
| `free` | подпись и транскрипт, без Claude | 0 |
| `cheap` | + текст с экрана (Claude Haiku) | 0.002–0.005 |
| `standard` (по умолчанию) | + Claude Opus правит имена и термины в транскрипте | 0.008–0.025 |
| `best` | текст с экрана через Claude Sonnet, стабильнее на мелких надписях | 0.03–0.065 |

В веб-интерфейсе к этому добавляется анализ: Haiku на `cheap`, Sonnet на `standard`, Opus на `best`, от $0.001 до ~$0.03 за рилс.

Опции `--ocr`, `--llm-fix/--no-llm-fix`, `--ocr-model`, `--fix-model` перекрывают уровень. Фактическая стоимость печатается в сводке.

## Использование

```bash
uv run reel2text https://www.instagram.com/reel/XXXX/
uv run reel2text -f links.txt -o notes/ --lang ru        # файл со ссылками, по одной на строку
uv run reel2text -f links.txt --cookies-from-browser chrome --sleep 8
uv run reel2text URL --backend faster --model medium --device cpu
uv run reel2text URL --ocr-interval 0.5 --keep-media --force
uv run reel2text -f links.txt --tier cheap               # без интерактивного вопроса
uv run reel2text URL --tier free --ocr local             # офлайн, без Claude
```

- Бэкенд выбирается сам: `mlx` на Apple Silicon с extra `[mac]`, иначе `faster`. Переопределяется через `--backend`.
- Язык определяется автоматически, `--lang` задаёт его явно и для Whisper, и для OCR.
- Готовые рилсы (есть `<shortcode>.md`) пропускаются. `--force` обрабатывает их заново.
- Сначала доступ анонимный. Если не вышло и задан `--cookies-from-browser`, повтор идёт с cookies браузера и дальше по батчу они используются сразу.
- Рилс без речи (по VAD речи меньше 2 с или меньше 5% длительности) получает в Transcript пометку «No speech detected», Whisper на нём не запускается.
- Текст с экрана: кадры берутся раз в `--ocr-interval` секунд, одинаковые отбрасываются, остальные (не больше 60) уходят в Claude одним запросом. Вшитые субтитры, которые повторяют речь, пропускаются: речь уже есть в Transcript.
- `--llm-fix` отдаёт транскрипт в Claude вместе с именем автора, подписью и текстом с экрана. Модель возвращает только точечные правки ошибок распознавания (имена, бренды, термины). Применяет их код, поэтому остальной текст измениться не может. Список правок пишется под транскриптом.
- Ошибка на одном рилсе не останавливает батч. В конце печатается сводка OK / SKIP / FAIL, код выхода 1, если был хоть один FAIL.
- `--ocr none` отключает текст с экрана. `--ocr-min-conf` задаёт порог уверенности для `--ocr local`.

## Как устроено

```
ссылка → yt-dlp (видео) → ffmpeg (аудио 16 кГц) → Silero VAD → Whisper ─┐
                        └→ ffmpeg (кадр в секунду) → отсев дублей → Claude vision ─┤
                                                     Claude: правка имён в транскрипте ←┘ → .md + .json
веб: + Claude-анализ → Obsidian / Todoist / копирование
```

| Модуль | Что делает |
|---|---|
| `fetch.py` | shortcode из ссылки, скачивание через yt-dlp (анонимно, потом cookies) |
| `transcribe.py` | аудио через ffmpeg, VAD, бэкенды mlx-whisper / faster-whisper, правка транскрипта Claude |
| `ocr.py` | выборка и дедупликация кадров, текст с экрана через Claude или EasyOCR |
| `claude.py` | один вызов Claude со структурированным JSON-ответом и учётом стоимости |
| `pipeline.py` | уровни цены, оценка стоимости, обработка одного рилса целиком |
| `render.py` | Markdown-файл рилса |
| `cli.py` | командная строка, выбор уровня, `serve`, `adduser` |
| `server.py`, `web/index.html` | веб-интерфейс (FastAPI + чистый JS), вход, данные пользователей |
| `analyze.py` | конспект, оценка, хабы, задачи |
| `obsidian.py`, `todoist.py`, `export.py` | заметка по шаблону, задачи, текст для копирования и .md |
| `config.py` | `config.toml`, пользователи, пароли |

## Разработка

```bash
uv sync --extra mac      # или без extra на Linux
uv run pytest            # ~40 тестов, без сети, Claude и моделей Whisper
```
Тесты подменяют все внешние вызовы. Тест кадров использует ffmpeg и пропускается, если его нет.

```bash
uv run ruff check . && uv run ruff format .   # линтер и форматирование
```
CI (`.github/workflows/ci.yml`) на каждый push в `main` и на каждый PR проверяет: `uv.lock` синхронен с `pyproject.toml`, ruff, синтаксис JS страницы, тесты на Linux (Python 3.11–3.13), Windows и macOS. Dependabot раз в неделю предлагает обновления зависимостей; yt-dlp приходит отдельным PR, потому что его обновления чинят скачивание после изменений в Instagram.

`prototype/reel2text.py` — исходный однофайловый прототип: только подпись и транскрипт.

Инструмент для личного использования: скачивайте только то, что вам доступно, и соблюдайте правила Instagram.
