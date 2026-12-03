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

- Проверенный commit: `9eeb57b33129442c39b34082273bf9fc928a8ce5`, ветка
  `feat/aurora-native-appearance`; GitHub Actions полностью прошёл на этом
  source revision. Результаты и runtime-QMP capture:
  [`ci-9eeb57b`](../.les/aurora-media-20261202/current-visual/ci-9eeb57b/).
- Run `47167886519` прошёл сборку Live ISO, BIOS smoke, GNOME capture и UEFI
  smoke. Artifact `localzet-gnome-50-qemu-screens` (`15707995478`, SHA-256
  ZIP `de7a2d9dc988814f453b4112307b9f451570be2a0eee8a3738abe36e3ff48c44`)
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
  являются пиксельным эталоном GNOME. В `9eeb57b` Appearance экран уплотнён;
  реальные QMP кадры Blue, Purple и Black теперь показывают все раскладки и
  кнопку Restore полностью над Dock.
- Run `47167886970` также прошёл BIOS и UEFI install smoke: Live ISO установил
  систему на выделенный виртуальный SSD, затем гость загрузился после
  перезагрузки без исходного Live окружения. Проверены обе firmware paths.
- Весь набор из восьми GitHub Actions workflows для `9eeb57b` завершился
  success. Локальный `make test`: 322 теста и 8 манифестов. QEMU на ноутбуке
  не запускался.

## Открытые gates

| Gate | Статус |
| --- | --- |
| GNOME 50 кадры Blue/Purple/Black и live BIOS/UEFI для `9eeb57b` | PASS |
| Desktop/Dock, Nautilus, Launcher, Quick Settings, Appearance, Settings, уведомления | PASS для `9eeb57b` |
| Apply каждой темы, restore point и возврат seeded GNOME state в target runtime | PASS для `9eeb57b` |
| Blur в Nautilus | PASS по framebuffer-метрикам для `9eeb57b` |
| 1920×1080, fractional/high-DPI, multi-monitor, keyboard-only и screen reader | OPEN |
| BIOS/UEFI install/reboot smoke на выделенном виртуальном SSD | PASS для `9eeb57b` |
| Физическая установка, обновление и восстановление установки | OPEN |
| Применение Windows/macOS desktop presets в GNOME Shell | OPEN |
| Визуальная приёмка владельцем; draft PR #137 | OPEN |

Технический GNOME design-gate готов для проверки владельцем; его решение
остаётся открытым. Resolution/accessibility и физические hardware gates описаны
в [`GNOME-50-SMOKE.md`](GNOME-50-SMOKE.md). Следующие release gates описаны в
[`VISUAL-RELEASE-GATE.md`](VISUAL-RELEASE-GATE.md) и
[`UEFI-INSTALL-TEST.md`](UEFI-INSTALL-TEST.md).
