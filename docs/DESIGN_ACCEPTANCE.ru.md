# Приёмка Aurora: нативный интерфейс

**Статус: открыта до runtime-проверки текущего checkout и решения владельца.**
Палитра, сборка, unit-тесты и отдельные снимки Settings не заменяют полный
просмотр GNOME Shell и системных приложений.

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
  настройки, очищаются при отключении расширения. Их внешний вид в GNOME
  runtime ещё не просмотрен.

## Текущее проверенное состояние

- Checkout: `feat/aurora-native-appearance`, HEAD `6ba331f`, с локальными
  незакоммиченными изменениями.
- `make test`: 276 Python-тестов и 8 манифестов прошли.
- GTK разрешил 2 фирменных и 25 upstream-иконок, включая папки, MIME,
  категории, системные статусы и actions. Проверка не меняла тему хоста.
- Текущий desktop DEB собран и извлечён. Permission-аудит: ноль
  group/world-writable объектов; данные `0644`, каталоги `0755`, исполняемые
  entrypoints `0755`.
- На GNOME-хосте открывались три Settings Appearance preview. Localzet Shell
  там не активен, поэтому снимки подтверждают палитры только внутри страницы и
  не проверяют Dock, Shell blur, Nautilus или глобальное применение темы.
- 2026-12-03 на GNOME 50.1 Wayland реальные кнопки Apply и Restore в Settings
  были нажаты через AT-SPI. Blue, Purple и Black применены последовательно в
  изолированном keyfile backend; значения GSettings, текст статуса и выбранная
  строка проверены после каждого действия. Restore вернул весь seeded-профиль,
  убрал точку восстановления и отключил кнопку. GSettings хоста остались
  прежними. Новый opaque matte fallback не пропускает текст терминала в пустые
  области окна. Кадры и SHA-256:
  [`settings-ui-apply-restore-host.json`](../.les/aurora-media-20261202/settings-ui-apply-restore-host.json)
  и [`контакт-лист`](../.les/aurora-media-20261202/settings-ui-apply-restore-contact.png).
  Это подтверждает только Settings-поверхность при неактивном Localzet Shell.
- Исторические QMP-кадры реальных GNOME 50 сцен сохранены в `dist/`, но их
  manifests не содержат source commit и SHA-256 ISO. Они не доказывают текущий
  diff.
- Новые локальные QEMU-прогоны не запускаются из-за нагрузки на ноутбук.
  Текущий ISO, BIOS/UEFI boot и полная трёхтематическая GNOME-сцена не проверены.

## Открытые gates

| Gate | Статус |
| --- | --- |
| Текущие GNOME 50 кадры Blue/Purple/Black с commit и ISO provenance | NOT VERIFIED |
| Desktop/Dock, Nautilus, Launcher, Quick Settings, Appearance, Settings и уведомления | NOT VERIFIED для текущего checkout |
| Реальная blur-оценка, масштабирование и проверка доступности | OPEN |
| Apply каждой темы и восстановление исходных GNOME значений в target runtime | NOT VERIFIED для текущего checkout |
| BIOS/UEFI live и install smoke текущего ISO | NOT VERIFIED |
| Физическое оборудование, обновление и восстановление установки | OPEN |
| Визуальная приёмка владельцем; draft PR #137 | OPEN |

Чтобы закрыть дизайн-gate, нужны новые кадры текущего checkout с привязкой к
commit и SHA-256 ISO, side-by-side сравнение с утверждёнными PNG, список
исправленных расхождений и решение владельца. Подробный runnable сценарий:
[`GNOME-50-SMOKE.md`](GNOME-50-SMOKE.md). Следующие release gates описаны в
[`VISUAL-RELEASE-GATE.md`](VISUAL-RELEASE-GATE.md) и
[`UEFI-INSTALL-TEST.md`](UEFI-INSTALL-TEST.md).
