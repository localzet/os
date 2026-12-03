# Приёмка Aurora: нативный интерфейс

**Статус: runtime-проверка commit `351beb8` пройдена; визуальная приёмка
владельцем и дополнительные release gates остаются открыты.**

## Контракт дизайна

- Aurora Blue — default; Purple и Black — равноправные альтернативы.
- Переключение доступно в Settings → Appearance. Переключателя темы в верхней
  панели нет.
- Сохраняется оригинальная Localzet-компоновка; Windows-подобная панель задач
  и macOS-подобный Dock — дополнительные presets.
- Целевой runtime — Ubuntu 26.04, GNOME 50, Wayland. Концепты задают стиль, но
  не являются пиксельными макетами нативных окон.
- Сторонние логотипы не рисуются. Для них используются установленные upstream
  иконки с Adwaita/hicolor fallback.

## Реализация в текущем checkout

- Live defaults задают Aurora Blue и горные Blue-обои. Единая семья
  upstream-иконок Localzet использует Yaru-blue для Blue, Yaru-purple для
  Purple и Yaru-purple-dark для Black с Adwaita/hicolor fallback.
- Appearance применяет палитру в пользовательской области, сохраняет
  restore point, сериализует apply/restore и имеет читаемый fallback при
  недоступном Localzet Shell.
- Dock обновляет закреплённые приложения, освобождает сигналы и поддерживает
  три раскладки; выбранный preset также задаёт оформление верхней панели.
- GTK/Shell CSS задают умеренные скругления и ограниченную прозрачность.
  Реальное качество blur подтверждается только кадрами работающей целевой
  сессии.
- Классы панели синхронизируются с `desktop-layout` при запуске и смене
  настройки, очищаются при отключении расширения. В текущем runtime видна
  оригинальная компактная раскладка; Windows/macOS presets показаны в Settings,
  но отдельно в GNOME Shell пока не применялись для визуальной проверки.

## Текущее проверенное состояние

- Проверенный commit: `351beb8465b5c6ce55decca2cc9b131d4bd2d2c8`, ветка
  `feat/aurora-native-appearance`; GitHub Actions run `47081065281` проверил
  именно этот source revision. Результаты сборки и runtime-QMP capture:
  [`ci-351beb8`](../.les/aurora-media-20261202/current-visual/ci-351beb8/).
- Run `47081065281` прошёл сборку Live ISO, BIOS smoke, GNOME capture и UEFI
  smoke. Artifact `localzet-gnome-50-qemu-screens` (`15707995478`, SHA-256
  ZIP `b3ad7ae156c8b6487b94e5ff8f1c3cbf3b1a97ec2ccd4df281063e5580a8759f`)
  содержит 44 QMP кадра Ubuntu 26.04/GNOME 50 Wayland, VT2, 1536×1024.
  Все PNG SHA-256 из manifest проверены; все кадры ненулевые и визуально
  содержат рабочий стол или ожидаемое окно.
- Кадры покрывают Desktop/Dock, Nautilus, Launcher, Quick Settings, Appearance,
  Settings, уведомления и терминал во всех трёх темах. Manifest фиксирует
  применение Aurora Blue/Purple/Black, соответствующие GTK/icon themes и
  обои. AT-SPI helper нажимает кнопки применения каждой темы и Restore;
  состояние после восстановления совпадает с seeded GNOME профилем, restore
  point удалён. Проверки выполнены в изолированном госте.
- GTK разрешил фирменные знаки Localzet (2/2) и все восемь проверяемых
  системных папок из ожидаемых upstream-наборов: Yaru-blue, Yaru-purple и
  Yaru-purple-dark. Отчёты: `icon-resolution-{blue,purple,black}.json`.
- Реальная оценка Nautilus: 14px blur, 0.601 backdrop transmission и
  67.3–72.1% улучшение blur-pattern по палитрам. Интерфейс остаётся читаемым;
  GTK поверхности матовые, Wallpaper не просвечивает резкими деталями.
- Сравнение с утверждёнными PNG подтвердило общий язык: горная сцена,
  центрированный Dock, бренд Localzet, тёмное стекло и три палитры. Концепты —
  обзорные product boards, поэтому их отдельные контейнерные и игровые окна не
  являются пиксельным эталоном GNOME. Видимое отличие и дефект для исправления:
  на Appearance первый экран показывает заголовок «Восстановление», но не его
  действие; текущая рабочая ветка уплотняет повторяющиеся раскладочные строки.
  Эту последнюю правку ещё должен проверить новый remote capture.
- Локальный QEMU не запускался. Локальный `make test` после правки Appearance:
  322 теста и 8 манифестов прошли; этот код ещё не включён в указанный CI run.

## Открытые gates

| Gate | Статус |
| --- | --- |
| GNOME 50 кадры Blue/Purple/Black и live BIOS/UEFI для `351beb8` | PASS |
| Desktop/Dock, Nautilus, Launcher, Quick Settings, Appearance, Settings, уведомления | PASS для `351beb8`; Appearance first-screen fix ждёт нового capture |
| Apply каждой темы, restore point и возврат seeded GNOME state в target runtime | PASS для `351beb8` |
| Blur в Nautilus | PASS по framebuffer-метрикам для `351beb8` |
| 1920×1080, fractional/high-DPI, multi-monitor, keyboard-only и screen reader | OPEN |
| BIOS/UEFI install smoke и аппаратная установка/восстановление | OPEN |
| Физическое оборудование, обновление и восстановление установки | OPEN |
| Применение Windows/macOS desktop presets в GNOME Shell | OPEN |
| Визуальная приёмка владельцем; draft PR #137 | OPEN |

Чтобы закрыть дизайн-gate, нужно проверить уплотнённый Appearance экран в новом
QMP run и получить решение владельца. Следующие resolution/accessibility,
installation и hardware gates описаны в:
[`GNOME-50-SMOKE.md`](GNOME-50-SMOKE.md). Следующие release gates описаны в
[`VISUAL-RELEASE-GATE.md`](VISUAL-RELEASE-GATE.md) и
[`UEFI-INSTALL-TEST.md`](UEFI-INSTALL-TEST.md).
