# Игровой запуск

Localzet поставляет `localzet-game-run`: он запускает указанную игру через
[`powerprofilesctl launch`](https://upower.pages.freedesktop.org/power-profiles-daemon/gdbus-org.freedesktop.UPower.PowerProfiles.html)
и держит выбранный профиль только пока работает процесс. После завершения
профилем снова управляет система. `performance` —
режим по умолчанию; `power-saver` можно указать явно. Если профиль не доступен,
ошибку возвращает `power-profiles-daemon`, а команда игры не запускается под
ложным обещанием ускорения.

Для Steam задайте в свойствах конкретной игры параметр запуска:

```text
localzet-game-run --profile performance -- gamemoderun %command%
```

[`gamemoderun`](https://github.com/FeralInteractive/gamemode) использует
GameMode, если пакет `gamemode` установлен. Без него
можно запускать игру напрямую через `localzet-game-run`. Для обычного
исполняемого файла используйте тот же шаблон с его путём после `--`.

В Ubuntu 26.04 кандидаты [`gamemode`](https://packages.ubuntu.com/en/resolute/gamemode)
и [`steam-installer`](https://packages.ubuntu.com/search?keywords=steam-installer&searchon=names&suite=resolute&section=all)
опубликованы в Ubuntu архивах. GameMode не гарантирует ускорение каждого приложения и применяет
только поддержанные платформой настройки. Steam устанавливается отдельно из
`multiverse`, предназначен для `amd64` и требует 32-битные графические
библиотеки. Localzet не включает Steam в базовый образ; установка игрового
модуля пока остаётся незавершённой.

**Не поддерживается этим инструментом:** автоматическая установка драйверов,
обход античита/DRM, разблокировка лимитов GPU, совместимость любой игры и
гарантия прироста производительности.
