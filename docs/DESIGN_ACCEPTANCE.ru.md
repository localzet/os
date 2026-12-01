# Приёмка Aurora: нативный интерфейс

## Цель и контракт

Целевая тема по умолчанию — Aurora Blue. Aurora Purple и Aurora Black —
равноправные альтернативы. Цветовые значения закреплены в
`assets/design-tokens.json`; выбор доступен только в Settings → Appearance,
переключателя в верхней панели нет.

Утверждённые владельцем PNG Blue/Purple/Black просмотрены из закрытого архива;
в публичный репозиторий они не копировались. Это концепт-board, а не снимки
работающей GNOME. В реализацию перенесены first-party SVG и горные WebP-обои.
Сторонние логотипы не рисуются и не включаются в пакет. PR #73 развивает
отдельную тему `Aurora`; эта ветка использует один системный идентификатор
темы `Localzet` с fallback Adwaita/hicolor. Согласование зафиксировано в
комментарии к PR #73; конкурирующее слияние не является частью этой работы.

## Изменения этой ветки

- `Localzet` объявляет восемь scalable-контекстов freedesktop, 16–256 px и
  fallback `Adwaita,hicolor`.
- Desktop entries Localzet используют first-party `Icon=` и AppStream metadata.
- Appearance применяет пользовательские обои, dark scheme, системный accent
  color, иконки и акцент Localzet Shell. Перед первым изменением сохраняется
  исходный снимок; ошибки отката сохраняют данные восстановления.
  Apply/restore используют общий
  межпроцессный lock.
- Appearance поддерживает GTK4 приложения пользовательским Aurora stylesheet:
  блок темы записывается в `gtk-4.0/gtk.css`, исходный файл и его права входят
  в тот же restore point. Пользовательские правила сохраняются, symlink
  отклоняется. Корневые поверхности GTK прозрачны, а оттенок и альфа остаются
  на внутренних поверхностях; это предотвращает почти непрозрачное сложение
  двух слоёв в Nautilus.
- Первые значения Live-сессии: горные Aurora Blue wallpaper, тема значков
  `Localzet`, dark scheme и Blue-акцент. Ручной вход в Appearance не требуется.
- Dock обновляет pinned apps при изменении `changed::pinned-apps` и освобождает
  подписку при уничтожении.
- Top bar остаётся компактной, без переключателя темы. Dock glyphs — 38 px;
  размеры и скругления Shell умеренные.
- Quick Settings получает прозрачную Aurora-поверхность, границу и тень вместе
  с фоновым blur; стиль снимается при выключении расширения.
- Dock и launcher используют GNOME `Shell.BlurEffect` с radius 18, умеренной
  прозрачностью, границами и тенями из утверждённых токенов. Если эффект
  недоступен, остаётся прозрачная поверхность без blur. Скругления, контраст и
  производительность нужно оценить на реальных GNOME кадрах.

## Доказательства и открытые gates

| Gate | Статус | Что требуется |
| --- | --- | --- |
| Approved PNG источники | PASS (reviewed) | Оригиналы Blue/Purple/Black просмотрены; это концепт-board, не GNOME captures |
| SVG, index и размеры 16/20/24/32/48/64/128/256 px | PASS (previous run) | Ветка до текущих правок: 120 SVG масштабировались через GdkPixbuf во всех восьми размерах |
| Первая оптическая проверка иконок | PARTIAL | 23 SVG приложений и папок просмотрены на 16/24/32/48 px; обрезания не видно, но оптический баланс в реальной GNOME-панели и Dock ещё открыт |
| DEB, icon cache и GSettings schema | PASS (`make desktop-deb`, run 46682515838) | Пакет собран; CSS-payload всех трёх тем совпал с исходниками |
| Shell extension bundle | PASS (run 46682515838) | GNOME 50 package workflow прошёл для текущего commit |
| Metadata desktop entries | PASS (P0 checks, run 46682516294) | Source workflow прошёл для текущего commit |
| Apply/rollback/restore concurrency | PASS (166 local tests, run 46682516142) | QMP сценарий применил Blue/Purple/Black, проверил Settings и восстановил сохранённый исходный вид |
| Dock pinned-app signal lifecycle | PASS (local contract tests) | Тест проверяет `changed::pinned-apps` и освобождение подписки; оценка полного Dock остаётся открытой |
| First-login defaults | PASS (run 46682516142) | QMP state до Appearance подтвердил Blue wallpaper и `Localzet` icon theme |
| GTK icon lookup и Shell журнал | PASS (run 46682516142) | Live QEMU workflow завершил разрешение имён и проверку Shell журнала без ошибки сценария |
| GNOME 50 Wayland captures | PASS (run 46682516142) | 32 кадра QMP, 1536×1024: все 9 сцен каждой темы, first login, restore source и восстановленное состояние. Качество нужно оценить отдельно |
| Nautilus GTK4 glass | PASS (QMP gate, run 46682516142) | Проверка wallpaper detail прошла для first-login Blue и Nautilus Blue/Purple/Black после прозрачного корневого окна |
| Comparison to approved PNG | NOT ACCEPTED | Локальный архив содержит только WebP-превью; оригинальные PNG требуют входа в Google Drive, а полный QMP ZIP CI пока недоступен для этого сеанса. Нужна проверка всех кадров side-by-side и список конкретных расхождений |
| Ранее снятые DevKit/Xvfb кадры | REJECTED | Blue/Purple/Black различались менее чем на 0,01% пикселей и не подтверждали качество всей сессии |
| QEMU BIOS/UEFI boot-marker | PASS (run 46682516142) | BIOS и UEFI smoke прошли; загрузка не закрывает дизайн-приёмку |
| Визуальная приёмка владельцем | OPEN | PR #137 оставить draft до явного принятия результата |

Скриншоты снимаются из полноценной Ubuntu 26.04 / GNOME 50 Wayland Live-сессии
через QEMU QMP framebuffer, а не GNOME Shell screenshot API. Происхождение и
SHA-256 каждого кадра пишутся в `manifest.json`. Успешный CI-захват подтверждает
только наличие кадров; он не выставляет качество UI и не закрывает визуальный
gate. Рабочий GNOME-хост и его настройки не используются для обхода запретов
screenshot/D-Bus.

## Локальные проверки

```sh
make test
make desktop-deb
make extension-zip
```

Подробности runtime-проверки и ручного сравнения: [`GNOME-50-SMOKE.md`](GNOME-50-SMOKE.md).
