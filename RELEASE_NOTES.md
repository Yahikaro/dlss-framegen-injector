## FG Injector

**Что нового в 0.2.1:** исправлена ошибка «BCJ2 filter is not supported by py7zr» при распаковке OptiScaler 0.9.5. Теперь архив распаковывается через 7-Zip (если установлен), tar.exe из Windows или официальный 7zr.exe, который скачивается с 7-zip.org.

Ставит Frame Generation (через [OptiScaler](https://github.com/optiscaler/OptiScaler)) в игры на RTX 20/30.

**Как запустить:** скачай `FGInjector.exe` ниже и запусти. Windows SmartScreen может ругаться на неподписанный exe: «Подробнее» → «Выполнить в любом случае».

- Сам находит игры: Steam, Epic, GOG, Ubisoft, Xbox app, EA, папки `X:\Games`, плюс можно добавить вручную
- Показывает совместимость: ✔ DLSS FG / ~ DLSS, FSR, XeSS / ✖ нет апскейлера, и графический API
- Скачивает свежий OptiScaler при установке, делает бэкап и откатывает одной кнопкой

В игре: `Insert` — меню OptiScaler, `End` — вкл/выкл FG. Не используй в онлайн-играх с античитом.
