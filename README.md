# FG Injector

Маленькая программа для Windows, которая ставит Frame Generation в игры на видеокартах **RTX 20xx / 30xx**.
Сама ничего не генерирует: она скачивает официальный релиз [OptiScaler](https://github.com/optiscaler/OptiScaler)
(внутри уже есть Nukem `dlssg-to-fsr3` и `fakenvapi`), кладёт его в папку игры, настраивает и умеет всё откатить.

## Как пользоваться

1. Скачай `FGInjector.exe` из Releases (или из артефакта последней сборки в Actions).
2. «Выбрать…» → корневая папка игры (например `...\steamapps\common\Subnautica 2`).
   Программа сама найдёт папку с главным exe (для Unreal Engine это `<Игра>\Binaries\Win64`).
3. Проверь режим:
   - **В игре есть DLSS Frame Generation** — включаешь DLSS FG в настройках игры как на RTX 40, кадры делает FSR 3 FG.
   - **Только апскейлер** — OptiFG поверх DLSS/FSR/XeSS. Возможны артефакты интерфейса, их лечит HUDfix в меню OptiScaler.
   - **Не трогать настройки** — всё выбираешь сам в меню OptiScaler.
4. «Установить». В игре: `Insert` — меню OptiScaler, `End` — вкл/выкл FG, `Page Up` — FPS.
5. «Удалить / откатить» возвращает игру как было: все заменённые файлы лежат в `_fg_injector_backup`.

## Если не работает

- Игра падает или мод не грузится → удали и поставь снова с другим именем DLL (`winmm.dll`, `version.dll`, `d3d12.dll`).
- Если в папке уже есть `dxgi.dll` (ReShade и т.п.), программа сама предложит другое имя.
- Запускай игру в borderless-окне, отключи оверлеи, которые инжектят Reflex (RTSS).
- Не используй в онлайн-играх с античитом: подмена DLL может привести к бану.

## Разработка

```
pip install -r requirements-dev.txt
python -m pytest -q
python -m fg_injector          # запустить окно
pyinstaller --onefile --windowed --name FGInjector run.py
```

Сборка `.exe` идёт автоматически в GitHub Actions на каждый push. Тег `v*` публикует релиз.

## Лицензии

Код этой программы — MIT. OptiScaler распространяется под GPL-3.0 и скачивается напрямую с его GitHub,
в этом репозитории нет файлов OptiScaler, NVIDIA, AMD или Intel.
